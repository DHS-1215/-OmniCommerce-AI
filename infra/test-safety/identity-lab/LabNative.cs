using System;
using System.IO;
using System.ComponentModel;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Security.AccessControl;
using Microsoft.Win32.SafeHandles;

// Shared by the lab service and the elevated script. Tests load only the file helpers.
public static class LabNative
{
    [StructLayout(LayoutKind.Sequential)]
    struct FileInfo {
        public uint Attributes, CreateLow, CreateHigh, AccessLow, AccessHigh, WriteLow, WriteHigh;
        public uint Volume, SizeHigh, SizeLow, Links, IndexHigh, IndexLow;
    }

    [DllImport("kernel32.dll", CharSet=CharSet.Unicode, SetLastError=true)]
    static extern SafeFileHandle CreateFile(string path,uint access,uint share,IntPtr security,uint mode,uint flags,IntPtr template);
    [DllImport("kernel32.dll", SetLastError=true)]
    static extern bool GetFileInformationByHandle(SafeFileHandle handle,out FileInfo info);
    [DllImport("kernel32.dll", SetLastError=true)]
    static extern bool SetFileInformationByHandle(SafeFileHandle handle,int kind,ref byte data,uint size);
    [StructLayout(LayoutKind.Sequential)]
    struct IoStatusBlock { public IntPtr Status, Information; }
    [DllImport("ntdll.dll")]
    static extern int NtSetInformationFile(SafeFileHandle handle,out IoStatusBlock status,byte[] data,uint size,int kind);
    [DllImport("ntdll.dll")]
    static extern int RtlNtStatusToDosError(int status);

    static Win32Exception Error() { return new Win32Exception(Marshal.GetLastWin32Error()); }

    public static SafeFileHandle Open(string path,uint access,bool directory)
    {
        return Open(path,access,directory,1);
    }
    static SafeFileHandle Open(string path,uint access,bool directory,uint share)
    {
        var handle=CreateFile(path,access,share,IntPtr.Zero,3,0x02200000,IntPtr.Zero);
        if(handle.IsInvalid) { var error=Error(); handle.Dispose(); throw error; }
        try { Identity(handle,directory); return handle; }
        catch { handle.Dispose(); throw; }
    }

    public static string Identity(SafeFileHandle handle,bool directory)
    {
        FileInfo info;
        if(!GetFileInformationByHandle(handle,out info)) throw Error();
        if ((info.Attributes & 0x400)!=0 || ((info.Attributes & 0x10)!=0)!=directory ||
            (!directory && info.Links!=1) || (info.IndexHigh==0 && info.IndexLow==0))
            throw new IOException("UNSAFE_FILE_IDENTITY");
        return String.Format("{0:X8}:{1:X8}{2:X8}",info.Volume,info.IndexHigh,info.IndexLow);
    }

    public static void Delete(SafeFileHandle handle,bool directory,string expected)
    {
        if(Identity(handle,directory)!=expected) throw new IOException("FILE_IDENTITY_CHANGED");
        byte remove=1;
        if(!SetFileInformationByHandle(handle,4,ref remove,1)) throw Error();
    }
    public static void DeletePath(string path,bool directory,string expected)
    {
        using(var parents=new ParentPins(path))
        using(var handle=Open(path,0x10080,directory)) {
            parents.VerifyPaths();
            Delete(handle,directory,expected);
        }
    }

    public static string Hash(byte[] bytes)
    {
        using(var sha=System.Security.Cryptography.SHA256.Create())
            return BitConverter.ToString(sha.ComputeHash(bytes)).Replace("-","");
    }

    // Use the same writer and verification boundaries for all staged payloads.
    public static void WriteStaged(FileStream stream,byte[] bytes,Action<string> checkpoint)
    {
        int half=bytes.Length/2;
        stream.Write(bytes,0,half);
        if(checkpoint!=null) checkpoint("PARTIAL");
        stream.Write(bytes,half,bytes.Length-half);
        if(checkpoint!=null) checkpoint("BEFORE_FLUSH");
        stream.Flush(true);
        if(checkpoint!=null) checkpoint("AFTER_FLUSH");
    }

    public static void CommitStage(string source,string destination,bool replace,string expected,
                                   string expectedId,Action<string> checkpoint)
    {
        if(replace) throw new IOException("REPLACEMENT_REQUIRES_PRIOR_IDENTITY");
        CommitStageCore(source,destination,expected,expectedId,null,checkpoint);
    }

    static void CommitStageCore(string source,string destination,string expected,string expectedId,
                                Action verifyTarget,Action<string> checkpoint)
    {
        RequireSameDirectory(source,destination);
        using(var parents=new ParentPins(source))
        using(var handle=Open(source,0x80010000,false))
        using(var stream=new FileStream(handle,FileAccess.Read))
        using(var sha=System.Security.Cryptography.SHA256.Create()) {
            if(Identity(handle,false)!=expectedId ||
               BitConverter.ToString(sha.ComputeHash(stream)).Replace("-","")!=expected)
                throw new IOException("STAGED_CONTENT_OR_ID_CHANGED");
            if(checkpoint!=null) checkpoint("VERIFIED");
            if(Identity(handle,false)!=expectedId) throw new IOException("STAGED_ID_CHANGED");
            Rename(handle,parents,destination,verifyTarget);
        }
        if(checkpoint!=null) checkpoint("PUBLISHED");
    }

    public static string FileHash(string path,string expectedId,int limit)
    {
        using(var handle=Open(path,0x80000000,false))
        using(var stream=new FileStream(handle,FileAccess.Read))
        using(var sha=System.Security.Cryptography.SHA256.Create()) {
            if(Identity(handle,false)!=expectedId || stream.Length>limit)
                throw new IOException("PUBLICATION_ID_OR_LENGTH_CHANGED");
            return BitConverter.ToString(sha.ComputeHash(stream)).Replace("-","");
        }
    }

    public static void ResumeReplace(string staged,string target,string priorId,string priorHash,
                                     string nextId,string nextHash,int limit,Action<string> checkpoint)
    {
        if(File.Exists(target)) {
            string current;
            using(var handle=Open(target,0x80,false)) current=Identity(handle,false);
            if(current==nextId) {
                if(File.Exists(staged) || FileHash(target,nextId,limit)!=nextHash)
                    throw new IOException("PUBLISHED_RECORD_CHANGED");
                return;
            }
            if(current!=priorId || FileHash(target,priorId,limit)!=priorHash)
                throw new IOException("PUBLICATION_TARGET_CHANGED");
        } else if(priorId!="" || priorHash!="") {
            throw new IOException("PUBLICATION_TARGET_MISSING");
        }
        if(FileHash(staged,nextId,limit)!=nextHash) throw new IOException("INCOMPLETE_PUBLICATION_STAGE");
        Action verifyTarget=null;
        if(priorId!="") verifyTarget=delegate {
            if(FileHash(target,priorId,limit)!=priorHash)
                throw new IOException("PUBLICATION_TARGET_CHANGED");
        };
        CommitStageCore(staged,target,nextHash,nextId,verifyTarget,checkpoint);
        if(FileHash(target,nextId,limit)!=nextHash) throw new IOException("PUBLICATION_VERIFY_FAILED");
    }

    public static void ResumeNew(string staged,string target,string expected,string expectedId)
    {
        if(File.Exists(target)) {
            if(File.Exists(staged)) throw new IOException("SOURCE_AND_DESTINATION_PRESENT");
            using(var handle=Open(target,0x80000000,false))
            using(var stream=new FileStream(handle,FileAccess.Read))
            using(var sha=System.Security.Cryptography.SHA256.Create()) {
                if(Identity(handle,false)!=expectedId ||
                   BitConverter.ToString(sha.ComputeHash(stream)).Replace("-","")!=expected)
                    throw new IOException("PUBLISHED_CONTENT_OR_ID_CHANGED");
            }
            return;
        }
        CommitStage(staged,target,false,expected,expectedId,null);
    }

    public static void VerifyReceipt(SafeFileHandle handle,string expectedIdentity,bool sourceExists)
    {
        if(sourceExists) throw new IOException("RECEIPT_SOURCE_AND_DESTINATION_PRESENT");
        if(Identity(handle,false)!=expectedIdentity) throw new IOException("RECEIPT_IDENTITY_CHANGED");
    }

    // Existing-target replacement also requires the caller's ACL and writer lock.
    sealed class ParentPins : IDisposable
    {
        readonly List<SafeFileHandle> handles=new List<SafeFileHandle>();
        readonly List<string> paths=new List<string>();
        public ParentPins(string path)
        {
            var directories=new Stack<string>();
            string full=Path.GetFullPath(path);
            if(full!=path || full.Length<4 || full[1]!=':' || full.IndexOf(':',2)>=0)
                throw new IOException("UNSAFE_PUBLICATION_PATH");
            for(string parent=Path.GetDirectoryName(full); parent!=null; parent=Path.GetDirectoryName(parent))
                directories.Push(parent);
            try {
                foreach(string entry in directories) {
                    handles.Add(Open(entry,0x81,true,3));
                    paths.Add(entry);
                }
            }
            catch { Dispose(); throw; }
        }
        public SafeFileHandle Parent { get { return handles[handles.Count-1]; } }
        public void VerifyPaths()
        {
            for(int i=0;i<handles.Count;i++)
                using(var current=Open(paths[i],0x80,true))
                    if(Identity(current,true)!=Identity(handles[i],true))
                        throw new IOException("MANUAL_RECOVERY_REQUIRED: PARENT_IDENTITY_CHANGED");
        }
        public void Dispose() { for(int i=handles.Count-1;i>=0;i--) handles[i].Dispose(); }
    }

    static void Rename(SafeFileHandle handle,ParentPins parents,string destination,Action verifyTarget)
    {
        parents.VerifyPaths();
        // Resolve only the final name relative to the already opened directory object.
        int lengthOffset=2*IntPtr.Size;
        string leaf=Path.GetFileName(destination);
        if(String.IsNullOrEmpty(leaf) || leaf.IndexOf(':')>=0) throw new IOException("UNSAFE_PUBLICATION_TARGET");
        var name=System.Text.Encoding.Unicode.GetBytes(leaf);
        var buffer=new byte[lengthOffset+4+name.Length+2];
        buffer[0]=verifyTarget!=null?(byte)1:(byte)0;
        byte[] root=IntPtr.Size==8
            ? BitConverter.GetBytes(parents.Parent.DangerousGetHandle().ToInt64())
            : BitConverter.GetBytes(parents.Parent.DangerousGetHandle().ToInt32());
        Buffer.BlockCopy(root,0,buffer,IntPtr.Size,IntPtr.Size);
        Buffer.BlockCopy(BitConverter.GetBytes(name.Length),0,buffer,lengthOffset,4);
        Buffer.BlockCopy(name,0,buffer,lengthOffset+4,name.Length);
        IoStatusBlock result;
        if(verifyTarget!=null) verifyTarget();
        int status=NtSetInformationFile(handle,out result,buffer,(uint)buffer.Length,10);
        if(status!=0) {
            var error=new Win32Exception(RtlNtStatusToDosError(status));
            error.Data["NTSTATUS"]=String.Format("0x{0:X8}",status);
            throw error;
        }
    }

    static void RequireSameDirectory(string source,string destination)
    {
        if(Path.GetFullPath(destination)!=destination ||
           !String.Equals(Path.GetDirectoryName(source),Path.GetDirectoryName(destination),StringComparison.OrdinalIgnoreCase))
            throw new IOException("PUBLISH_DIRECTORY_MISMATCH");
    }

    // Move the terminal cleanup receipt from the protected root to its immediate
    // parent. No replacement and no cross-volume copy are permitted.
    public static void ArchiveReceipt(string source,string destination,string expectedId)
    {
        const string root=@"C:\ProgramData\WS01IdentityLab_9db427a1";
        if(source!=Path.Combine(root,"phase.txt") || destination!=root+".cleanup-receipt")
            throw new IOException("RECEIPT_LOCATION_INVALID");
        ArchiveMove(source,destination,expectedId);
    }

    // One rename with no copy fallback. A destination partial-copy state cannot
    // be created by this operation. Production callers additionally fix the paths.
    public static void ArchiveMove(string source,string destination,string expectedId=null)
    {
        using(var parents=new ParentPins(source))
        using(var targets=new ParentPins(destination))
        using(var handle=Open(source,0x10080,false)) {
            if(expectedId!=null && Identity(handle,false)!=expectedId) throw new IOException("RECEIPT_IDENTITY_CHANGED");
            parents.VerifyPaths();
            Rename(handle,targets,destination,null);
        }
    }

    [DllImport("advapi32.dll", CharSet=CharSet.Unicode, SetLastError=true)]
    static extern IntPtr OpenSCManager(string host,string database,uint access);
    [DllImport("advapi32.dll", CharSet=CharSet.Unicode, SetLastError=true)]
    static extern IntPtr OpenService(IntPtr scm,string name,uint access);
    [DllImport("advapi32.dll", CharSet=CharSet.Unicode, SetLastError=true)]
    static extern IntPtr CreateService(IntPtr scm,string name,string display,uint access,uint type,
        uint start,uint error,string binary,string group,IntPtr tag,string dependencies,string account,string password);
    [DllImport("advapi32.dll", SetLastError=true)]
    static extern bool CloseServiceHandle(IntPtr handle);
    [DllImport("advapi32.dll", CharSet=CharSet.Unicode, SetLastError=true)]
    static extern bool QueryServiceConfig(IntPtr service,IntPtr buffer,uint size,out uint needed);
    [DllImport("advapi32.dll", CharSet=CharSet.Unicode, SetLastError=true)]
    static extern bool QueryServiceConfig2(IntPtr service,uint level,out uint info,uint size,out uint needed);
    [DllImport("advapi32.dll", CharSet=CharSet.Unicode, SetLastError=true)]
    static extern bool ChangeServiceConfig2(IntPtr service,uint level,ref uint info);
    [DllImport("advapi32.dll", SetLastError=true)]
    static extern bool SetServiceObjectSecurity(IntPtr service,uint flags,byte[] bytes);
    [DllImport("advapi32.dll", SetLastError=true)]
    static extern bool QueryServiceObjectSecurity(IntPtr service,uint flags,byte[] bytes,uint size,out uint needed);
    [DllImport("advapi32.dll", SetLastError=true)]
    static extern bool QueryServiceStatusEx(IntPtr service,int level,out Status status,int size,out uint needed);
    [DllImport("advapi32.dll", SetLastError=true)]
    static extern bool ControlService(IntPtr service,uint control,out BasicStatus status);
    [DllImport("advapi32.dll", SetLastError=true)]
    static extern bool DeleteService(IntPtr service);
    [DllImport("advapi32.dll", CharSet=CharSet.Unicode, SetLastError=true)]
    static extern bool StartService(IntPtr service,int count,string[] args);

    [StructLayout(LayoutKind.Sequential)]
    struct Config {
        public uint Type, Start, Error;
        public IntPtr Binary, Group;
        public uint Tag;
        public IntPtr Dependencies, Account, Display;
    }
    [StructLayout(LayoutKind.Sequential)]
    struct BasicStatus { public uint Type, State, Accepted, Error, Specific, Checkpoint, Wait; }
    [StructLayout(LayoutKind.Sequential)]
    struct Status { public BasicStatus Basic; public uint Pid, Flags; }

    // Shared state policy for the native adapter and the Fake SCM tests.
    public static void StopVerified(Action verify,Func<uint> state,Action stop,Action<uint> wait)
    {
        verify();
        uint observed=state();
        if(observed==1) return;
        if(observed!=3 && observed!=4) throw new IOException("FAILED_UNKNOWN: STOP_STATE="+observed);
        if(observed==4) {
            try { stop(); }
            catch(Win32Exception error) {
                uint current;
                try { current=state(); }
                catch(Exception query) { error.Data["StateQueryError"]=query; throw new IOException("FAILED_UNKNOWN: STOP_STATE_UNKNOWN",error); }
                if(error.NativeErrorCode==1062 && current==1) return;
                if(error.NativeErrorCode!=1061 || current!=3)
                    throw new IOException("FAILED_UNKNOWN: STOP_ERROR="+error.NativeErrorCode+" STATE="+current,error);
            }
        }
        wait(1);
        verify();
    }

    public static void DeleteVerified(Action verify,Func<uint> state,Action mark)
    {
        verify();
        uint observed=state();
        if(observed!=1) throw new IOException("FAILED_UNKNOWN: DELETE_STATE="+observed);
        try { mark(); }
        catch(Win32Exception error) {
            try { error.Data["ObservedState"]=state(); }
            catch(Exception query) { error.Data["StateQueryError"]=query; }
            throw new IOException("FAILED_UNKNOWN: DELETE_ERROR="+error.NativeErrorCode,error);
        }
    }

    static uint MapServiceAccess(uint mask)
    {
        // Service object generic mapping, not the SCM manager's mapping.
        uint mapped=mask & 0x0fffffffu;
        if((mask & 0x80000000u)!=0) mapped|=0x0002008du; // GENERIC_READ
        if((mask & 0x40000000u)!=0) mapped|=0x00020002u; // GENERIC_WRITE
        if((mask & 0x20000000u)!=0) mapped|=0x00020170u; // GENERIC_EXECUTE
        if((mask & 0x10000000u)!=0) mapped|=0x000f01ffu; // SERVICE_ALL_ACCESS
        return mapped;
    }

    public static bool ServiceDescriptorsMatch(RawSecurityDescriptor expected,RawSecurityDescriptor actual)
    {
        const ControlFlags relevant=ControlFlags.OwnerDefaulted |
            ControlFlags.DiscretionaryAclPresent | ControlFlags.DiscretionaryAclDefaulted |
            ControlFlags.DiscretionaryAclProtected | ControlFlags.DiscretionaryAclAutoInherited |
            ControlFlags.DiscretionaryAclAutoInheritRequired |
            ControlFlags.DiscretionaryAclUntrusted | ControlFlags.ServerSecurity;
        if(expected==null || actual==null || expected.Owner==null || actual.Owner==null ||
            !expected.Owner.Equals(actual.Owner) || (expected.ControlFlags & relevant)!=(actual.ControlFlags & relevant) ||
            (expected.ControlFlags & ControlFlags.DiscretionaryAclPresent)==0)
            return false;
        var wanted=expected.DiscretionaryAcl;
        var observed=actual.DiscretionaryAcl;
        // A null or absent DACL cannot establish the lab's security policy.
        if(wanted==null || observed==null || wanted.Revision!=observed.Revision || wanted.Count!=observed.Count)
            return false;
        for(int i=0;i<wanted.Count;i++) {
            var left=wanted[i] as QualifiedAce;
            var right=observed[i] as QualifiedAce;
            if(left==null || right==null || left.GetType()!=right.GetType() ||
                (!(left is CommonAce) && !(left is ObjectAce)) || left.IsCallback || right.IsCallback ||
                (left.AceQualifier!=AceQualifier.AccessAllowed && left.AceQualifier!=AceQualifier.AccessDenied) ||
                left.AceType!=right.AceType || left.AceFlags!=right.AceFlags || left.BinaryLength!=right.BinaryLength)
                return false;
            uint expectedMask=unchecked((uint)left.AccessMask);
            uint actualMask=unchecked((uint)right.AccessMask);
            if(actualMask!=expectedMask && actualMask!=MapServiceAccess(expectedMask)) return false;

            // The supported ACE layouts both store AccessMask immediately after the
            // four-byte header. Compare every other byte, including SID and Object ACE fields.
            var expectedAce=new byte[left.BinaryLength];
            var actualAce=new byte[right.BinaryLength];
            left.GetBinaryForm(expectedAce,0);
            right.GetBinaryForm(actualAce,0);
            Buffer.BlockCopy(actualAce,4,expectedAce,4,4);
            for(int j=0;j<expectedAce.Length;j++)
                if(expectedAce[j]!=actualAce[j]) return false;
        }
        return true;
    }

    public sealed class Service : IDisposable
    {
        IntPtr handle;
        Action verified;
        bool deleteRequested;
        Service(IntPtr opened) { handle=opened; }
        public static Service Register(string name,string instance)
        {
            if(name!="WS01IdentityLab_9db427a1" ||
               !System.Text.RegularExpressions.Regex.IsMatch(instance ?? "",@"\A[0-9a-f]{32}\z"))
                throw new ArgumentException("UNEXPECTED_SERVICE");
            var scm=OpenSCManager(null,null,3);
            if(scm==IntPtr.Zero) throw Error();
            try {
                var created=CreateService(scm,name,name+"_"+instance,0x00070037,16,3,1,
                    @"C:\ProgramData\WS01IdentityLab_9db427a1\IdentityLab.exe",null,IntPtr.Zero,null,@"NT SERVICE\"+name,null);
                if(created==IntPtr.Zero) throw Error();
                return new Service(created);
            } finally { CloseServiceHandle(scm); }
        }
        public Service(string name)
        {
            if(name!="WS01IdentityLab_9db427a1") throw new ArgumentException("UNEXPECTED_SERVICE");
            var scm=OpenSCManager(null,null,1);
            if(scm==IntPtr.Zero) throw Error();
            try {
                handle=OpenService(scm,name,0x00070037);
                if(handle==IntPtr.Zero) throw Error();
            } finally { CloseServiceHandle(scm); }
        }
        public void Dispose() {
            if(handle==IntPtr.Zero) return;
            if(!CloseServiceHandle(handle)) throw Error();
            handle=IntPtr.Zero;
        }
        public static void RequireAbsent(string name)
        {
            if(name!="WS01IdentityLab_9db427a1") throw new ArgumentException("UNEXPECTED_SERVICE");
            var scm=OpenSCManager(null,null,1);
            if(scm==IntPtr.Zero) throw Error();
            try {
                var probe=OpenService(scm,name,4);
                if(probe!=IntPtr.Zero) {
                    CloseServiceHandle(probe);
                    throw new IOException("MANUAL_RECOVERY_REQUIRED: SERVICE_NAME_PRESENT");
                }
                var error=Error();
                if(error.NativeErrorCode!=1060)
                    throw new IOException("FAILED_UNKNOWN: SERVICE_ABSENCE_ERROR="+error.NativeErrorCode,error);
            } finally { CloseServiceHandle(scm); }
        }
        public string Descriptor()
        {
            return ReadDescriptor().GetSddlForm(AccessControlSections.Owner|AccessControlSections.Access);
        }
        RawSecurityDescriptor ReadDescriptor()
        {
            uint needed;
            QueryServiceObjectSecurity(handle,5,null,0,out needed);
            if(needed==0 || needed>65536) throw Error();
            var bytes=new byte[needed];
            if(!QueryServiceObjectSecurity(handle,5,bytes,needed,out needed)) throw Error();
            return new RawSecurityDescriptor(bytes,0);
        }
        public void Verify(string binary,string account,bool complete,string descriptor,string instance)
        {
            verified=null;
            VerifyCore(binary,account,complete,descriptor,instance);
            verified=delegate { VerifyCore(binary,account,complete,descriptor,instance); };
        }
        void VerifyCore(string binary,string account,bool complete,string descriptor,string instance)
        {
            if(handle==IntPtr.Zero || deleteRequested ||
               !System.Text.RegularExpressions.Regex.IsMatch(instance ?? "",@"\A[0-9a-f]{32}\z"))
                throw new IOException("MANUAL_RECOVERY_REQUIRED: SERVICE_INSTANCE_UNVERIFIED");
            uint needed;
            QueryServiceConfig(handle,IntPtr.Zero,0,out needed);
            if(needed==0 || needed>65536) throw Error();
            var buffer=Marshal.AllocHGlobal((int)needed);
            try {
                if(!QueryServiceConfig(handle,buffer,needed,out needed)) throw Error();
                var config=(Config)Marshal.PtrToStructure(buffer,typeof(Config));
                if(config.Type!=16 || config.Start!=3 || Marshal.PtrToStringUni(config.Binary)!=binary ||
                    Marshal.PtrToStringUni(config.Display)!="WS01IdentityLab_9db427a1_"+instance ||
                    !String.Equals(Marshal.PtrToStringUni(config.Account),account,StringComparison.OrdinalIgnoreCase))
                    throw new IOException("MANUAL_RECOVERY_REQUIRED: SERVICE_CONFIG_OR_INSTANCE_CHANGED");
            } finally { Marshal.FreeHGlobal(buffer); }
            uint sidType;
            if(!QueryServiceConfig2(handle,5,out sidType,4,out needed)) throw Error();
            if(complete ? sidType!=1 : sidType>1) throw new IOException("SERVICE_SID_TYPE_CHANGED");
            if(!ServiceDescriptorsMatch(new RawSecurityDescriptor(descriptor),ReadDescriptor()))
                throw new IOException("SERVICE_DESCRIPTOR_CHANGED");
        }
        public void Configure(string sddl)
        {
            VerifyBound();
            uint unrestricted=1;
            if(State()!=1) throw new IOException("SERVICE_NOT_STOPPED");
            if(!ChangeServiceConfig2(handle,5,ref unrestricted)) throw Error();
            var sd=new RawSecurityDescriptor(sddl);
            var bytes=new byte[sd.BinaryLength];
            sd.GetBinaryForm(bytes,0);
            if(!SetServiceObjectSecurity(handle,4,bytes)) throw Error();
        }
        public uint State()
        {
            uint needed;
            Status state;
            if(!QueryServiceStatusEx(handle,0,out state,Marshal.SizeOf(typeof(Status)),out needed)) throw Error();
            return state.Basic.State;
        }
        public void Wait(uint expected)
        {
            var timer=System.Diagnostics.Stopwatch.StartNew();
            uint observed;
            while((observed=State())!=expected) {
                if(timer.ElapsedMilliseconds>=15000) throw new TimeoutException("FAILED_UNKNOWN: SERVICE_STATE_TIMEOUT STATE="+observed);
                System.Threading.Thread.Sleep(100);
            }
        }
        public void Stop()
        {
            StopVerified(VerifyBound,State,delegate {
                BasicStatus status;
                if(!ControlService(handle,1,out status)) throw Error();
            },Wait);
        }
        public void Delete()
        {
            DeleteVerified(VerifyBound,State,delegate { if(!DeleteService(handle)) throw Error(); });
            deleteRequested=true;
        }
        public void Start(string[] args)
        {
            VerifyBound();
            if(State()!=1) throw new IOException("SERVICE_NOT_STOPPED");
            if(!StartService(handle,args.Length,args)) throw Error();
        }
        void VerifyBound()
        {
            if(verified==null) throw new IOException("MANUAL_RECOVERY_REQUIRED: SERVICE_HANDLE_UNVERIFIED");
            verified();
        }
    }
}
