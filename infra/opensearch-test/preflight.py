"""Read-only Docker metadata preflight; this does not authorize bootstrap.

The current Compose node is intentionally blocked. This tool does not connect
to OpenSearch, inspect container environment variables, or write any files.
It is only one prerequisite of a future initialization controller.
"""
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

PROJECT = "omni-commerce-ai-test"
SERVICE = "opensearch"
VOLUME = "omni-commerce-ai-test_test_opensearch_data"
LOGICAL_VOLUME = "test_opensearch_data"
DATA_PATH = "/usr/share/opensearch/data"
IMAGE = "opensearchproject/opensearch:2.11.1"
CLUSTER = "ws01-opensearch-test"
FORMAT = (
    '{"id":{{json .Id}},"image":{{json .Image}},'
    '"running":{{json .State.Running}},'
    '"project":{{json (index .Config.Labels "com.docker.compose.project")}},'
    '"service":{{json (index .Config.Labels "com.docker.compose.service")}},'
    '"network_mode":{{json .HostConfig.NetworkMode}},"ports":{{json .HostConfig.PortBindings}},'
    '"networks":{{json .NetworkSettings.Networks}},"mounts":{{json .Mounts}}}'
)
VOLUME_FORMAT = (
    '{"name":{{json .Name}},"driver":{{json .Driver}},'
    '"created":{{json .CreatedAt}},'
    '"project":{{json (index .Labels "com.docker.compose.project")}},'
    '"logical":{{json (index .Labels "com.docker.compose.volume")}}}'
)


class Refused(Exception):
    pass


def configuration_sha256():
    """Hash the exact candidate security files without hashing any secrets."""
    root = Path(__file__).resolve().parent
    files = ("opensearch.yml", "security/config.yml", "security/internal_users.yml",
             "security/roles.yml", "security/roles_mapping.yml", "security/action_groups.yml",
             "security/tenants.yml", "security/nodes_dn.yml", "security/whitelist.yml")
    directory = root / "security"
    if directory.is_symlink() or not directory.is_dir():
        raise Refused("SECURITY_CONFIG_DIRECTORY_INVALID")
    actual = {item.name for item in directory.iterdir()}
    if actual != {Path(name).name for name in files[1:]}:
        raise Refused("SECURITY_CONFIG_SET_CHANGED")
    digest = hashlib.sha256()
    for name in files:
        path = root / name
        if path.is_symlink() or not path.is_file():
            raise Refused("CONFIG_FILE_INVALID")
        content = path.read_bytes()
        digest.update(name.encode("utf-8") + b"\0" + len(content).to_bytes(8, "big") + content)
    return digest.hexdigest()


def docker(*args):
    try:
        p = subprocess.run(["docker", *args], text=True, capture_output=True, timeout=20, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        raise Refused("DOCKER_QUERY_FAILED") from exc
    if p.returncode:
        raise Refused("DOCKER_QUERY_FAILED")
    return p.stdout.strip()


def validate_metadata(container, volume, image_id):
    """Return an identity snapshot, or refuse on any mismatch.

    CreatedAt is recorded but is not an immutable volume ID or proof of an
    empty/new volume; neither this function nor the CLI claims otherwise.
    """
    if container.get("project") != PROJECT or container.get("service") != SERVICE:
        raise Refused("CONTAINER_LABEL_MISMATCH")
    if container.get("running") is not True:
        raise Refused("CONTAINER_NOT_RUNNING")
    if container.get("network_mode") in ("host", "none"):
        raise Refused("INVALID_NETWORK_MODE")
    if not re.fullmatch(r"[0-9a-f]{64}", str(container.get("id", ""))):
        raise Refused("CONTAINER_ID_INVALID")
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", str(image_id)) or container.get("image") != image_id:
        raise Refused("IMAGE_ID_MISMATCH")
    mounts = container.get("mounts")
    if not isinstance(mounts, list):
        raise Refused("MOUNTS_UNKNOWN")
    data = [m for m in mounts if m.get("Destination") == DATA_PATH]
    if len(data) != 1 or data[0].get("Type") != "volume" or data[0].get("Name") != VOLUME or data[0].get("RW") is not True:
        raise Refused("DATA_VOLUME_MISMATCH")
    if any(m.get("Type") == "volume" and m.get("Name") != VOLUME for m in mounts):
        raise Refused("UNEXPECTED_VOLUME_DETECTED")
    if (volume.get("name"), volume.get("project"), volume.get("logical"), volume.get("driver")) != (
        VOLUME, PROJECT, LOGICAL_VOLUME, "local"
    ) or not volume.get("created"):
        raise Refused("VOLUME_METADATA_MISMATCH")
    return {
        "container_id": container["id"], "image_id": image_id,
        "project": PROJECT, "service": SERVICE,
        "volume_name": VOLUME, "volume_created_at": volume["created"],
        "expected_cluster": CLUSTER,
    }


def collect_metadata():
    context = docker("context", "show")
    if not context:
        raise Refused("CONTEXT_UNKNOWN")
    ids = docker("ps", "-aq", "--no-trunc", "--filter", f"label=com.docker.compose.project={PROJECT}",
                 "--filter", f"label=com.docker.compose.service={SERVICE}").splitlines()
    if len(ids) != 1 or not re.fullmatch(r"[0-9a-f]{64}", ids[0]):
        raise Refused("TARGET_CONTAINER_NOT_UNIQUE")
    try:
        container = json.loads(docker("inspect", "--type", "container", "--format", FORMAT, ids[0]))
        volume = json.loads(docker("volume", "inspect", "--format", VOLUME_FORMAT, VOLUME))
    except (ValueError, TypeError) as exc:
        raise Refused("METADATA_INVALID") from exc
    if container.get("id") != ids[0]:
        raise Refused("CONTAINER_ID_MISMATCH")
    image_id = docker("image", "inspect", "--format", "{{.Id}}", IMAGE)
    result = validate_metadata(container, volume, image_id)
    result["docker_context"] = context
    result["config_sha256"] = configuration_sha256()
    return result


def validate_run(run, container, volume, image_id, network):
    if not re.fullmatch(r"ws01os[0-9a-f]{12}", run):
        raise Refused("PROJECT_NOT_APPROVED")
    volname = run + "_test_opensearch_data"
    netname = run + "_test_data"
    if container.get("project") != run or container.get("service") != SERVICE or container.get("running") is not True:
        raise Refused("CONTAINER_IDENTITY_MISMATCH")
    if container.get("image") != image_id or not re.fullmatch(r"sha256:[0-9a-f]{64}", str(image_id)):
        raise Refused("IMAGE_ID_MISMATCH")
    if container.get("ports") not in (None, {}) or set((container.get("networks") or {}).keys()) != {netname}:
        raise Refused("NETWORK_OR_PORT_MISMATCH")
    if container.get("network_mode") in ("host", "none"):
        raise Refused("NETWORK_MODE_INVALID")
    if network.get("name") != netname or network.get("project") != run or network.get("logical") != "test_data" or network.get("internal") is not True:
        raise Refused("NETWORK_IDENTITY_MISMATCH")
    if (volume.get("name"), volume.get("project"), volume.get("logical"), volume.get("driver")) != (volname, run, LOGICAL_VOLUME, "local"):
        raise Refused("VOLUME_IDENTITY_MISMATCH")
    mounts = container.get("mounts")
    if not isinstance(mounts, list) or len(mounts) != 5:
        raise Refused("MOUNTS_INVALID")
    expected = {
        DATA_PATH: ("volume", volname, True),
        "/usr/share/opensearch/config/opensearch.yml": ("bind", "/infra/opensearch-test/opensearch.yml", False),
        "/usr/share/opensearch/config/ws01/node/node.pem": ("bind", "/.ws01-secrets/" + run + "/node/node.pem", False),
        "/usr/share/opensearch/config/ws01/node/node-key.pem": ("bind", "/.ws01-secrets/" + run + "/node/node-key.pem", False),
        "/usr/share/opensearch/config/ws01/public/ca.pem": ("bind", "/.ws01-secrets/" + run + "/public/ca.pem", False),
    }
    if {m.get("Destination") for m in mounts} != set(expected):
        raise Refused("MOUNT_DESTINATION_MISMATCH")
    for mount in mounts:
        kind, source, rw = expected[mount["Destination"]]
        actual = mount.get("Name") if kind == "volume" else str(mount.get("Source", "")).replace("\\", "/").lower()
        if mount.get("Type") != kind or mount.get("RW") is not rw or not (actual == source if kind == "volume" else actual.endswith(source.lower())):
            raise Refused("MOUNT_SOURCE_MISMATCH")
    return True


def collect_run(run):
    if not re.fullmatch(r"ws01os[0-9a-f]{12}", run):
        raise Refused("PROJECT_NOT_APPROVED")
    ids = docker("ps", "-aq", "--no-trunc", "--filter", f"label=com.docker.compose.project={run}",
                 "--filter", f"label=com.docker.compose.service={SERVICE}").splitlines()
    if len(ids) != 1 or not re.fullmatch(r"[0-9a-f]{64}", ids[0]):
        raise Refused("TARGET_CONTAINER_NOT_UNIQUE")
    container = json.loads(docker("inspect", "--type", "container", "--format", FORMAT, ids[0]))
    if container.get("id") != ids[0]:
        raise Refused("CONTAINER_ID_MISMATCH")
    volume = json.loads(docker("volume", "inspect", "--format", VOLUME_FORMAT, run + "_test_opensearch_data"))
    nf = ('{"name":{{json .Name}},"project":{{json (index .Labels "com.docker.compose.project")}},'
          '"logical":{{json (index .Labels "com.docker.compose.network")}},"internal":{{json .Internal}}}')
    network = json.loads(docker("network", "inspect", "--format", nf, run + "_test_data"))
    image_id = docker("image", "inspect", "--format", "{{.Id}}", IMAGE)
    return container, volume, image_id, network


def main():
    try:
        if len(sys.argv) == 3 and sys.argv[1] in ("check-run", "negative-check"):
            run = sys.argv[2]
            container, volume, image_id, network = collect_run(run)
            validate_run(run, container, volume, image_id, network)
            if sys.argv[1] == "negative-check":
                for bad_container, bad_volume in ((dict(container, project="omni-commerce-ai"), volume),
                                                   (container, dict(volume, name="omni-commerce-ai_omni_opensearch_data"))):
                    try:
                        validate_run(run, bad_container, bad_volume, image_id, network)
                    except Refused:
                        continue
                    raise Refused("NEGATIVE_CHECK_FAILED")
                print("WRONG_PROJECT_AND_VOLUME_REJECTED")
            else:
                print("TEST_PROJECT_VOLUME_NETWORK_PORT_MOUNTS_OK")
            return 0
        collect_metadata()
    except Refused as exc:
        print(f"METADATA_REFUSED: {exc}", file=sys.stderr)
        return 1
    # Cluster identity, certificate mounts, security-index status and new
    # volume attestation require independent checks that are not yet wired.
    print("METADATA_OK; BOOTSTRAP_REFUSED: cluster, certificates, index and new-volume attestation UNKNOWN")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
