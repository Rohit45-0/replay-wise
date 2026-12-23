"""Create an AWS Lambda Python 3.12 x86_64 artifact on Windows, macOS or Linux."""
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import urlopen
from zipfile import ZipFile, ZIP_DEFLATED
import shutil
import hashlib
import subprocess

ROOT = Path(__file__).resolve().parents[1]


def main():
    out = ROOT / "artifacts"
    out.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="replywise-build-") as temp:
        target = Path(temp)
        subprocess.run(["uv", "pip", "install", "--no-config", "--no-cache", "--only-binary", ":all:",
                        "--python-platform", "x86_64-manylinux_2_28", "--python-version", "3.12",
                        "--target", str(target), "-r", str(ROOT / "infra" / "runtime.lock")], check=True)
        shutil.copytree(ROOT / "src" / "replywise", target / "replywise", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        with urlopen("https://truststore.pki.rds.amazonaws.com/global/global-bundle.pem", timeout=20) as response:
            cert = response.read(1024 * 1024)
        if b"BEGIN CERTIFICATE" not in cert:
            raise RuntimeError("AWS trust bundle unavailable")
        (target / "replywise" / "rds.pem").write_bytes(cert)
        with ZipFile(out / "replywise.zip", "w", ZIP_DEFLATED, compresslevel=6) as archive:
            for file in sorted(target.rglob("*")):
                path = file.relative_to(target)
                if file.is_file() and "__pycache__" not in path.parts and path.parts[0] != "bin":
                    archive.write(file, path.as_posix())
            size = sum(entry.file_size for entry in archive.infolist())
            if size > 250 * 1024 * 1024:
                raise ValueError("Lambda uncompressed size limit exceeded.")
        print(f"Built artifacts/replywise.zip ({size / 1024**2:.1f} MiB unpacked)")
    names = ["artifacts/replywise.zip", "infra/template.yml", "infra/deploy.py", "infra/cloudshell.sh", "docs/STAGING.md"]
    with ZipFile(out / "replywise-staging.zip", "w") as package:
        checksums = []
        for name in names:
            source = ROOT / name
            package.write(source, name)
            checksums.append(hashlib.sha256(source.read_bytes()).hexdigest() + "  " + name)
        package.writestr("SHA256SUMS", "\n".join(checksums) + "\n")
    print("Portable CloudShell release: artifacts/replywise-staging.zip")


if __name__ == "__main__":
    main()
