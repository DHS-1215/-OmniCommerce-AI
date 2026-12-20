using System;
using System.IO;
using System.IO.Pipes;
using System.Linq;
using System.Runtime.InteropServices;
using System.Security.AccessControl;
using System.Security.Cryptography;
using System.Security.Principal;
using System.ServiceProcess;
using System.Text;
using System.Threading;
using System.Collections.Generic;
using Microsoft.Win32.SafeHandles;

sealed class IdentityLab : ServiceBase
{
    internal const string NameId = "WS01IdentityLab_9db427a1";
    internal const string PipeId = "omnicommerce-ws01-broker-lab-v1";
    internal const string ClientSid = "S-1-5-21-132827112-4062629672-303359464-1001";
    internal const string Root = @"C:\ProgramData\WS01IdentityLab_9db427a1";
    [DllImport("kernel32.dll", SetLastError=true, CharSet=CharSet.Unicode)]
    static extern SafePipeHandle CreateNamedPipe(string name, uint mode, uint pipeMode,
        uint instances, uint outSize, uint inSize, uint timeout, ref Attributes attributes);
    [DllImport("kernel32.dll", SetLastError=true)]
    internal static extern bool GetNamedPipeClientSessionId(SafePipeHandle handle, out uint session);
    [DllImport("advapi32.dll", SetLastError=true)]
    static extern bool GetTokenInformation(IntPtr token, int type, IntPtr buffer, int size, out int needed);
    [StructLayout(LayoutKind.Sequential)]
    struct Attributes { public int Length; public IntPtr Descriptor; public int Inherit; }

    [StructLayout(LayoutKind.Sequential)]
    struct SidAndAttributes { public IntPtr Sid; public uint Flags; }
    [StructLayout(LayoutKind.Sequential)]
    struct TokenGroupsLayout { public uint Count; public SidAndAttributes First; }

    const uint Enabled = 0x04;
    const uint DenyOnly = 0x10;

    static uint GroupAttributes(IntPtr token, SecurityIdentifier sid)
    {
        IntPtr groups=TokenInfo(token,2);
        try
        {
            int count=Marshal.ReadInt32(groups);
            if (count<0 || count>1024) throw new InvalidOperationException("TOKEN_GROUP_COUNT_INVALID");
            int offset=Marshal.OffsetOf(typeof(TokenGroupsLayout),"First").ToInt32();
            int stride=Marshal.SizeOf(typeof(SidAndAttributes));
            for (int i=0;i<count;i++)
            {
                var group=(SidAndAttributes)Marshal.PtrToStructure(
                    IntPtr.Add(groups,offset+i*stride),typeof(SidAndAttributes));
                if (new SecurityIdentifier(group.Sid).Equals(sid)) return group.Flags;
            }
            return 0;
        }
        finally { Marshal.FreeHGlobal(groups); }
    }

    static bool IsEnabled(uint flags) { return (flags & (Enabled|DenyOnly))==Enabled; }

    NamedPipeServerStream pipe;
    Thread worker;
    volatile bool stopping;
    string stage;
    readonly HashSet<Guid> requests = new HashSet<Guid>();
    SecurityIdentifier serviceSid;

    static void Main() { ServiceBase.Run(new IdentityLab()); }
    IdentityLab() { ServiceName=NameId; AutoLog=false; }

    protected override void OnStart(string[] args)
    {
        serviceSid=(SecurityIdentifier)new NTAccount("NT SERVICE",NameId).Translate(typeof(SecurityIdentifier));
        using (var current=WindowsIdentity.GetCurrent())
        {
            if (!current.User.Equals(serviceSid)) throw new InvalidOperationException("SERVICE_USER_SID_MISMATCH");
            if (!IsEnabled(GroupAttributes(current.Token,serviceSid)))
                throw new InvalidOperationException("SERVICE_GROUP_SID_MISSING_DISABLED_OR_DENY_ONLY");
            if (IsEnabled(GroupAttributes(current.Token,new SecurityIdentifier("S-1-5-32-544"))))
                throw new InvalidOperationException("SERVICE_TOKEN_ADMINISTRATOR");
        }
        pipe=OpenPipe();
        try {
            string path=Path.Combine(Root,"private","evidence.bin");
            if (File.Exists(path+".replacement")) throw new IOException("EVIDENCE_PUBLICATION_PENDING");
            if (args.Length==3 && (args[0]=="corruption" || args[0]=="restore")) {
                Guid nonce;
                if (!Guid.TryParseExact(args[1],"N",out nonce)) throw new IOException("BAD_CORRUPTION_NONCE");
                if (args[0]=="corruption") {
                    ObserveCorruption(path,nonce.ToString("N"),args[2]);
                    throw new IOException("DPAPI_REJECTION_OBSERVED");
                }
                VerifyRestoration(path,args[2]);
                stage="ORIGINAL_KEY_RESTORED";
            } else {
                if (args.Length!=0 && (args.Length!=1 || args[0]!="initial")) throw new IOException("BAD_START_ARGUMENTS");
                stage=TestKey(path,args.Length==1);
            }
        }
        catch { pipe.Dispose(); throw; }
        worker=new Thread(Serve);
        worker.IsBackground=true;
        worker.Start();
    }

    NamedPipeServerStream OpenPipe()
    {
        // Allow only client read/write data and SYNCHRONIZE. FILE_CREATE_PIPE_INSTANCE is excluded.
        var descriptor = new RawSecurityDescriptor("O:" + serviceSid.Value + "D:P(A;;GA;;;" +
            serviceSid.Value + ")(A;;0x100003;;;" + ClientSid + ")");
        var bytes=new byte[descriptor.BinaryLength];
        descriptor.GetBinaryForm(bytes,0);
        var pinned=GCHandle.Alloc(bytes,GCHandleType.Pinned);
        try
        {
            var attr=new Attributes { Length=Marshal.SizeOf(typeof(Attributes)), Descriptor=pinned.AddrOfPinnedObject() };
            // DUPLEX, OVERLAPPED, FIRST_PIPE_INSTANCE. Byte mode, REJECT_REMOTE_CLIENTS.
            var handle=CreateNamedPipe(@"\\.\pipe\" + PipeId,0x40080003,8,1,512,512,2000,ref attr);
            if (handle.IsInvalid) { int error=Marshal.GetLastWin32Error(); handle.Dispose(); throw new System.ComponentModel.Win32Exception(error); }
            return new NamedPipeServerStream(PipeDirection.InOut,true,false,handle);
        }
        finally { pinned.Free(); }
    }

    static byte[] Tag(byte[] key)
    {
        using (var hmac=new HMACSHA256(key)) return hmac.ComputeHash(Encoding.ASCII.GetBytes("ws01-identity-lab/restart/v1"));
    }

    static bool Equal(byte[] a, byte[] b)
    {
        if (a.Length!=b.Length) return false;
        int diff=0;
        for(int i=0;i<a.Length;i++) diff|=a[i]^b[i];
        return diff==0;
    }

    static string Hash(byte[] bytes) {
        using (var sha=SHA256.Create()) return BitConverter.ToString(sha.ComputeHash(bytes)).Replace("-","");
    }

    static void PublishNew(string path,byte[] bytes) {
        string temp=path+".pending";
        using(var file=new FileStream(temp,FileMode.CreateNew,FileAccess.Write,FileShare.None,4096,FileOptions.WriteThrough)) {
            LabNative.WriteStaged(file,bytes,null);
        }
        string identity;
        using(var handle=LabNative.Open(temp,0x80,false)) identity=LabNative.Identity(handle,false);
        LabNative.CommitStage(temp,path,false,Hash(bytes),identity,null);
    }

    static void ObserveCorruption(string path,string nonce,string expectedHash) {
        using(var handle=LabNative.Open(path,0x80000000,false))
        using(var stream=new FileStream(handle,FileAccess.Read)) {
            if(stream.Length<=32 || stream.Length>4096) throw new IOException("INVALID_DPAPI_RECORD");
            byte[] bytes=new byte[stream.Length];
            using(var reader=new BinaryReader(stream)) {
                bytes=reader.ReadBytes(bytes.Length);
                if(Hash(bytes)!=expectedHash) throw new IOException("CORRUPTION_INPUT_MISMATCH");
                byte[] unexpected;
                try { unexpected=ProtectedData.Unprotect(bytes.Skip(32).ToArray(),null,DataProtectionScope.CurrentUser); }
                catch(CryptographicException) {
                    string marker=Path.Combine(Path.GetDirectoryName(path),"dpapi-rejection."+nonce);
                    PublishNew(marker,Encoding.ASCII.GetBytes("DPAPI_UNPROTECT_FAILED "+nonce+" "+expectedHash));
                    return;
                }
                Array.Clear(unexpected,0,unexpected.Length);
                throw new IOException("DPAPI_ACCEPTED_CORRUPTION");
            }
        }
    }

    static void VerifyEvidence(byte[] evidence,byte[] key)
    {
        if (evidence.Length<=32 || evidence.Length>4096) throw new InvalidOperationException("INVALID_DPAPI_RECORD");
        byte[] recovered=ProtectedData.Unprotect(evidence.Skip(32).ToArray(),null,DataProtectionScope.CurrentUser);
        try
        {
            if (recovered.Length!=32 || !Equal(Tag(recovered),evidence.Take(32).ToArray()) ||
                (key!=null && !Equal(key,recovered))) throw new InvalidOperationException("DPAPI_ORIGINAL_KEY_MISMATCH");
        }
        finally { Array.Clear(recovered,0,recovered.Length); }
    }

    static void VerifyRestoration(string path,string expectedHash)
    {
        if(File.Exists(path+".pending") || File.Exists(path+".replacement"))
            throw new IOException("EVIDENCE_PUBLICATION_PENDING");
        using(var handle=LabNative.Open(path,0x80000000,false))
        using(var stream=new FileStream(handle,FileAccess.Read))
        using(var reader=new BinaryReader(stream)) {
            if(stream.Length<=32 || stream.Length>4096) throw new IOException("INVALID_DPAPI_RECORD");
            byte[] bytes=reader.ReadBytes((int)stream.Length);
            if(Hash(bytes)!=expectedHash) throw new IOException("RESTORE_INPUT_MISMATCH");
            VerifyEvidence(bytes,null);
        }
    }

    static string TestKey(string path,bool initial)
    {
        bool existing=File.Exists(path);
        string pending=path+".pending";
        if(existing && File.Exists(pending)) throw new IOException("EVIDENCE_SOURCE_AND_DESTINATION_PRESENT");
        if(!existing && initial && File.Exists(pending)) {
            // Under the private directory contract, only a complete DPAPI record
            // with a matching HMAC can be resumed. Partial bytes are preserved.
            string identity;
            byte[] staged;
            using(var handle=LabNative.Open(pending,0x80000000,false))
            using(var stream=new FileStream(handle,FileAccess.Read))
            using(var reader=new BinaryReader(stream)) {
                identity=LabNative.Identity(handle,false);
                if(stream.Length<=32 || stream.Length>4096) throw new IOException("INVALID_PENDING_EVIDENCE");
                staged=reader.ReadBytes((int)stream.Length);
                VerifyEvidence(staged,null);
            }
            LabNative.ResumeNew(pending,path,Hash(staged),identity);
            existing=true;
        }
        if (!existing && !initial) throw new InvalidOperationException("UNEXPECTED_KEY_RECORD_STATE");
        byte[] key=null;
        try
        {
            if (!existing)
            {
                key=new byte[32];
                using (var rng=RandomNumberGenerator.Create()) rng.GetBytes(key);
                byte[] blob=ProtectedData.Protect(key,null,DataProtectionScope.CurrentUser);
                PublishNew(path,Tag(key).Concat(blob).ToArray());
            }
            byte[] evidence=File.ReadAllBytes(path);
            VerifyEvidence(evidence,key);
            byte[] corrupt=evidence.Skip(32).ToArray();
            corrupt[corrupt.Length-1]^=1;
            byte[] unexpected=null;
            try { unexpected=ProtectedData.Unprotect(corrupt,null,DataProtectionScope.CurrentUser); }
            catch (CryptographicException) { }
            if (unexpected!=null) { Array.Clear(unexpected,0,unexpected.Length); throw new InvalidOperationException("DPAPI_CORRUPTION_ACCEPTED"); }
            return existing ? "ORIGINAL_KEY_RESTORED" : "KEY_CREATED_VERIFIED";
        }
        finally { if(key!=null) Array.Clear(key,0,key.Length); }
    }

    static IntPtr TokenInfo(IntPtr token, int kind)
    {
        int needed;
        GetTokenInformation(token,kind,IntPtr.Zero,0,out needed);
        if (needed<=0 || needed>65536) throw new InvalidOperationException("TOKEN_INFORMATION_UNKNOWN");
        var result=Marshal.AllocHGlobal(needed);
        if (GetTokenInformation(token,kind,result,needed,out needed)) return result;
        Marshal.FreeHGlobal(result);
        throw new InvalidOperationException("TOKEN_INFORMATION_UNKNOWN");
    }

    string Peer()
    {
        string result=null;
        uint clientSession;
        if (!GetNamedPipeClientSessionId(pipe.SafePipeHandle,out clientSession))
            throw new InvalidOperationException("SESSION_UNKNOWN");
        pipe.RunAsClient(delegate {
            using(var identity=WindowsIdentity.GetCurrent(true))
            {
                if(identity==null || identity.User.Value!=ClientSid) throw new UnauthorizedAccessException();
                IntPtr session=TokenInfo(identity.Token,12);
                IntPtr label=IntPtr.Zero;
                try
                {
                    if ((uint)Marshal.ReadInt32(session)!=clientSession || clientSession==0) throw new UnauthorizedAccessException();
                    label=TokenInfo(identity.Token,25);
                    var il=new SecurityIdentifier(Marshal.ReadIntPtr(label));
                    if (il.Value!="S-1-16-8192") throw new UnauthorizedAccessException();
                    uint interactive=GroupAttributes(identity.Token,new SecurityIdentifier("S-1-5-4"));
                    uint administrators=GroupAttributes(identity.Token,new SecurityIdentifier("S-1-5-32-544"));
                    if(!IsEnabled(interactive) || IsEnabled(administrators)) throw new UnauthorizedAccessException();
                    result="token_sid=" + identity.User.Value + " session=" + clientSession +
                        " integrity=" + il.Value + " interactive_flags=" + interactive + " administrators_flags=" + administrators;
                }
                finally { Marshal.FreeHGlobal(session); if(label!=IntPtr.Zero) Marshal.FreeHGlobal(label); }
            }
        });
        using(var own=WindowsIdentity.GetCurrent())
            if (!own.User.Equals(serviceSid)) throw new InvalidOperationException("REVERT_FAILED");
        return result;
    }

    void Serve()
    {
        while(!stopping)
        {
            try
            {
                pipe.WaitForConnection();
                var input=new byte[257];
                int length=0;
                var limit=System.Diagnostics.Stopwatch.StartNew();
                while(length<input.Length)
                {
                    var read=pipe.BeginRead(input,length,1,null,null);
                    bool ready;
                    using(var wait=read.AsyncWaitHandle)
                        ready=wait.WaitOne(Math.Max(0,2000-(int)limit.ElapsedMilliseconds));
                    if(!ready) { pipe.Dispose(); pipe=OpenPipe(); break; }
                    if(pipe.EndRead(read)==0) break;
                    if(input[length++]==10) break;
                }
                if(!pipe.IsConnected) continue;
                string answer="INVALID";
                if(length>=257) answer="OVERSIZE";
                else if(length>0 && input[length-1]==10)
                {
                    string peer=Peer();
                    var req=Encoding.ASCII.GetString(input,0,length-1).Split(' ');
                    Guid id;
                    if(req.Length==2 && req[0]!="1") answer="INVALID_VERSION";
                    else if(req.Length==2 && Guid.TryParseExact(req[1],"N",out id))
                    {
                        if (requests.Contains(id)) answer="REPLAY";
                        else if(requests.Count>=128) answer="QUOTA";
                        else { requests.Add(id); answer=stage+" "+peer+" service_user_sid="+serviceSid.Value+" service_group_enabled=true"; }
                    }
                }
                byte[] response=Encoding.ASCII.GetBytes(answer+"\n");
                var write=pipe.BeginWrite(response,0,response.Length,null,null);
                using(var wait=write.AsyncWaitHandle)
                    if(!wait.WaitOne(2000)) { pipe.Dispose(); pipe=OpenPipe(); continue; }
                pipe.EndWrite(write);
            }
            catch (UnauthorizedAccessException) { }
            catch (IOException) { }
            catch (ObjectDisposedException) { if(!stopping) throw; }
            finally { if(!stopping && pipe.IsConnected) pipe.Disconnect(); }
        }
    }

    protected override void OnStop()
    {
        stopping=true;
        if(pipe!=null) pipe.Dispose();
        if(worker!=null) worker.Join(3500);
    }
}
