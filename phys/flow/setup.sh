#!/usr/bin/env bash
# setup.sh - leave a clean Linux x86_64 machine ready to run the Tiny Tapeout
# ttihp27a flow (IHP SG13CMOS5L) locally. No root, no Docker, nothing outside
# this project folder: everything goes to <project>/tools.
#
# Host needs: bash, curl, git, tar, xz, sha256sum, taskset, and bubblewrap
# (bwrap) allowed to create user namespaces (the default on Ubuntu >= 25.04).
#
# Safe to run again: finished parts are skipped. Usage: flow/setup.sh
set -euo pipefail

FLOW=$(cd "$(dirname "$(readlink -f "$0")")" && pwd)
ROOT=$(dirname "$FLOW")
T=$ROOT/tools

# ---- pinned versions ---------------------------------------------------------
# tt-gds-action tag ttihp27a = cb8b42247b1281559588339aa31dc0229e10a273. It asks for
# Python 3.11, LibreLane 3.1.0, PDK e73adb40 and tt-support-tools "main" (a moving
# branch: the commit below is main on 2026-12-31).
TT_TOOLS_COMMIT=c32fff6af67e5c959a4ffdd608e95bfa8bf3b199
LIBRELANE_VERSION=3.1.0
# linux/amd64 manifest of ghcr.io/librelane/librelane:3.1.0
LIBRELANE_DIGEST=sha256:e2b603ee622ec05352b3311cbbb0eae787781085db929c2eef006c531e536f6a
PDK_FAMILY=ihp-sg13
PDK_COMMIT=e73adb4045731ddec21634146d536380057f6a26
PYTHON_VERSION=3.11.18
UV_VERSION=0.14.0
UV_SHA256=5ef099434875a9c9178db4c6d058b829f9b0619aaf9258ee38dec848acc216b9
NIX_VERSION=2.31.2
NIX_SHA256=d1f67c86eed016214864ba08bfb9529c307aea7e8fafb74853f96fcc3bfd8a60
# Python packages without a pin of their own resolve to what PyPI had on this date
PYPI_DATE=2026-12-31T00:00:00Z

say() { printf '\n== %s\n' "$*"; }
for c in curl git tar xz sha256sum taskset bwrap; do
  command -v $c >/dev/null || { echo "missing: $c (needs root: sudo apt install bubblewrap curl git xz-utils util-linux)"; exit 1; }
done
bwrap --ro-bind / / true || {
  echo "bwrap cannot create user namespaces. The owner has to run, once, as root:"
  echo "  sudo sysctl -w kernel.apparmor_restrict_unprivileged_userns=0"; exit 1; }

mkdir -p "$T"/{bin,dl,tmp}
echo '*' > "$T/.gitignore"
export UV_CACHE_DIR=$T/uv-cache UV_PYTHON_INSTALL_DIR=$T/python UV_NO_CONFIG=1 UV_PYTHON_PREFERENCE=only-managed
export UV_PYTHON_INSTALL_BIN=0 UV_LINK_MODE=hardlink

fetch() { # url sha256 file
  [ -f "$3" ] || { curl -fL --retry 5 -sS -o "$3.part" "$1"; mv "$3.part" "$3"; }
  echo "$2  $3" | sha256sum -c --quiet -
}

say "uv $UV_VERSION and Python $PYTHON_VERSION"
fetch "https://github.com/astral-sh/uv/releases/download/$UV_VERSION/uv-x86_64-unknown-linux-gnu.tar.gz" $UV_SHA256 "$T/dl/uv-$UV_VERSION.tar.gz"
tar -xzf "$T/dl/uv-$UV_VERSION.tar.gz" -C "$T/bin" --strip-components=1
UV=$T/bin/uv
"$UV" python install -q $PYTHON_VERSION

say "tt-support-tools $TT_TOOLS_COMMIT"
[ -d "$T/tt" ] || git clone -q https://github.com/TinyTapeout/tt-support-tools "$T/tt"
git -C "$T/tt" checkout -q --detach $TT_TOOLS_COMMIT

say "Python environments (tt-support-tools + LibreLane, precheck)"
venv() { # dir packages...
  local d=$1; shift
  [ -x "$d/bin/python" ] || "$UV" venv -q --python $PYTHON_VERSION "$d"
  "$UV" pip install -q --python "$d/bin/python" --exclude-newer $PYPI_DATE "$@"
}
venv "$T/venv-tt" -r "$T/tt/requirements.txt" librelane==$LIBRELANE_VERSION
venv "$T/venv-precheck" -r "$T/tt/precheck/requirements.txt"

say "PDK $PDK_FAMILY $PDK_COMMIT"
[ -d "$T/pdk/ihp-sg13cmos5l" ] || "$T/venv-tt/bin/ciel" enable --pdk-root "$T/pdk" --pdk-family $PDK_FAMILY $PDK_COMMIT

say "LibreLane $LIBRELANE_VERSION container image, unpacked without Docker"
cat > "$T/bin/pull_image.py" <<'PY'
"""pull_image.py <repository> <manifest digest> <directory>: unpacks a ghcr.io image."""
import hashlib, json, os, shutil, stat, subprocess, sys, tarfile, urllib.request

repo, digest, out = sys.argv[1:]
base = f"https://ghcr.io/v2/{repo}"
token = json.load(urllib.request.urlopen(f"https://ghcr.io/token?scope=repository:{repo}:pull"))["token"]
TYPES = "application/vnd.docker.distribution.manifest.v2+json, application/vnd.oci.image.manifest.v1+json"


def blob(kind, d, path):
    subprocess.run(["curl", "-fsSL", "--retry", "5", "-H", f"Authorization: Bearer {token}",
                    "-H", f"Accept: {TYPES}", "-o", path, f"{base}/{kind}/{d}"], check=True)
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 22):
            h.update(chunk)
    assert "sha256:" + h.hexdigest() == d, f"bad checksum of {d}"


tmp = out + ".part"
if os.path.exists(tmp):
    subprocess.run(["chmod", "-R", "u+rwX", tmp]); shutil.rmtree(tmp)
os.makedirs(tmp + "/rootfs")
blob("manifests", digest, tmp + "/manifest.json")
manifest = json.load(open(tmp + "/manifest.json"))
blob("blobs", manifest["config"]["digest"], tmp + "/config.json")
for layer in manifest["layers"]:
    print("layer", layer["digest"], layer["size"], flush=True)
    path = tmp + "/layer"
    blob("blobs", layer["digest"], path)
    with tarfile.open(path) as tar:
        for m in tar:
            name = os.path.basename(m.name)
            if name.startswith(".wh."):
                gone = os.path.join(tmp, "rootfs", os.path.dirname(m.name), name[4:])
                if os.path.lexists(gone):
                    shutil.rmtree(gone) if os.path.isdir(gone) and not os.path.islink(gone) else os.unlink(gone)
                continue
            if m.ischr() or m.isblk():
                continue
            if m.isdir():
                m.mode |= stat.S_IRWXU
            path_out = os.path.join(tmp, "rootfs", m.name)
            if not m.isdir() and os.path.lexists(path_out):
                os.unlink(path_out)  # a later layer rewrites a read-only file
            tar.extract(m, tmp + "/rootfs", filter="tar")
    os.unlink(path)
os.rename(tmp, out)
PY
IMG=$T/librelane-$LIBRELANE_VERSION
[ -d "$IMG" ] || "$T/venv-tt/bin/python" "$T/bin/pull_image.py" librelane/librelane $LIBRELANE_DIGEST "$IMG"

# A "docker" that runs that image with bubblewrap: LibreLane --dockerized, as called by
# tt_tool.py --harden, works unchanged. The container only sees this project folder
# (not the whole home directory, which LibreLane asks for) and has no network.
mkdir -p "$T/shim"
cat > "$T/shim/docker" <<'PY'
#!/usr/bin/env python3
import json, os, shutil, subprocess, sys, tempfile

TOOLS = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
ROOT = os.path.dirname(TOOLS)
args = sys.argv[1:]
if args[0] == "info":
    print(json.dumps({"DockerRootDir": TOOLS, "SecurityOptions": ["name=rootless"]}))
elif args[0] == "--version":
    print("Docker version 99.0.0, build bubblewrap")
elif args[0] == "images":
    print("REPOSITORY\n" + args[1])
elif args[0] == "run":
    env, cwd, i = {}, "/", 1
    while args[i].startswith("-"):
        a = args[i]
        if a in ("--rm", "-i", "-t"):
            i += 1
            continue
        v = args[i + 1]
        i += 2
        if a == "-e":
            env.update([v.split("=", 1)])
        elif a == "-w":
            cwd = v
        elif a not in ("--name", "-v", "--user", "--network", "--security-opt"):
            sys.exit(f"docker shim: unknown option {a}")
    image = os.path.join(TOOLS, "librelane-" + args[i].rsplit(":", 1)[1])
    cfg = json.load(open(image + "/config.json"))["config"]
    env = {**dict(e.split("=", 1) for e in cfg["Env"]), "HOME": "/tmp", **env}
    if "PYTHON_CPU_COUNT" in os.environ:  # LibreLane counts all the CPUs, not the ones it may use
        env["PYTHON_CPU_COUNT"] = os.environ["PYTHON_CPU_COUNT"]
    tmp = tempfile.mkdtemp(dir=TOOLS + "/tmp")  # on disk: /tmp of the host may be RAM
    cmd = ["bwrap", "--die-with-parent", "--unshare-pid", "--unshare-net", "--clearenv"]
    for d in sorted(os.listdir(image + "/rootfs")):
        p = f"{image}/rootfs/{d}"
        if d in ("proc", "dev", "tmp"):
            continue
        cmd += ["--symlink", os.readlink(p), "/" + d] if os.path.islink(p) else ["--ro-bind", p, "/" + d]
    cmd += ["--proc", "/proc", "--dev", "/dev", "--bind", tmp, "/tmp", "--bind", ROOT, ROOT, "--chdir", cwd]
    for k, v in env.items():
        cmd += ["--setenv", k, v]
    code = subprocess.call(cmd + args[i + 1:])
    shutil.rmtree(tmp, ignore_errors=True)
    sys.exit(code)
else:
    sys.exit(f"docker shim: unknown command {args[0]}")
PY
chmod +x "$T/shim/docker"
# ll <command>: any tool of that image (openroad, sta, yosys, klayout...) from the current folder
cat > "$T/bin/ll" <<'SH'
#!/usr/bin/env bash
T=$(dirname "$(dirname "$(readlink -f "$0")")")
exec "$T/shim/docker" run -e PDK_ROOT="$T/pdk" -e PDK=ihp-sg13cmos5l -w "$PWD" ghcr.io/librelane/librelane:LLV "$@"
SH
sed -i "s/LLV/$LIBRELANE_VERSION/" "$T/bin/ll"; chmod +x "$T/bin/ll"

say "Precheck tools (KLayout and Magic of tt/precheck/default.nix) with Nix $NIX_VERSION, in <project>/tools/nix"
# nixrun: a command with tools/nix mounted as /nix
cat > "$T/bin/nixrun" <<'SH'
#!/usr/bin/env bash
T=$(dirname "$(dirname "$(readlink -f "$0")")")
args=()
for d in /bin /lib /lib64 /sbin; do
  [ -L $d ] && args+=(--symlink "$(readlink $d)" $d) || args+=(--ro-bind-try $d $d)
done
exec bwrap --die-with-parent --ro-bind /usr /usr --ro-bind /etc /etc --ro-bind /run /run "${args[@]}" \
  --proc /proc --dev /dev --bind "$T/tmp" /tmp --bind "$T/nix" /nix --bind "$(dirname "$T")" "$(dirname "$T")" \
  --setenv HOME "$T/nix-home" --setenv TMPDIR /tmp --chdir "$PWD" "$@"
SH
chmod +x "$T/bin/nixrun"
if [ ! -s "$T/precheck-path" ]; then
  fetch "https://releases.nixos.org/nix/nix-$NIX_VERSION/nix-$NIX_VERSION-x86_64-linux.tar.xz" $NIX_SHA256 "$T/dl/nix-$NIX_VERSION.tar.xz"
  mkdir -p "$T"/{nix/store,nix/var/nix,nix-home,nix-dist}
  tar -xJf "$T/dl/nix-$NIX_VERSION.tar.xz" -C "$T/nix-dist" --strip-components=1
  cp -a --update=none "$T"/nix-dist/store/* "$T/nix/store/"
  NIXBIN=$(ls -d "$T"/nix/store/*-nix-$NIX_VERSION/bin | head -1); NIXBIN=/nix/store/${NIXBIN#"$T/nix/store/"}
  CERT=/etc/ssl/certs/ca-certificates.crt
  "$T/bin/nixrun" "$NIXBIN/nix-store" --init
  "$T/bin/nixrun" "$NIXBIN/nix-store" --load-db < "$T/nix-dist/.reginfo"
  (cd "$T/tt/precheck" && NIX_SSL_CERT_FILE=$CERT NIX_BUILD_SHELL=/bin/bash NIX_CONFIG=$'sandbox = false\nbuild-users-group =\nmax-jobs = 4' \
    "$T/bin/nixrun" "$NIXBIN/nix-shell" default.nix --pure --run 'dirname $(command -v klayout); dirname $(command -v magic)') > "$T/precheck-path.part"
  paste -sd: "$T/precheck-path.part" > "$T/precheck-path"
  rm -rf "$T/precheck-path.part" "$T/nix-dist"
fi

say "Versions"
"$T/venv-tt/bin/python" --version
PATH=$T/shim:$PATH "$T/venv-tt/bin/python" -m librelane --docker-no-tty --dockerized --version 2>&1 | grep -i "librelane v" || true
grep -H . "$T/pdk/ihp-sg13cmos5l/SOURCES" || true
"$T/bin/nixrun" env PATH="$(cat "$T/precheck-path"):$PATH" sh -c 'klayout -v; magic --version'
du -sh "$T"
echo "Ready. Next: flow/harden.sh <folder with src/ and info.yaml> <run name>"
