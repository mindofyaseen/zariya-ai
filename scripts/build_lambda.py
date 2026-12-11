"""Build build/lambda.zip for the API and worker Lambdas (python3.12, x86_64).
Bundles src/zariya, the fictional sample files and Linux wheels of requirements.txt. boto3 comes from the runtime."""
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "build" / "lambda"


def main() -> None:
    shutil.rmtree(OUT, ignore_errors=True)
    OUT.mkdir(parents=True)
    subprocess.run([sys.executable, "-m", "pip", "install", "-q", "-r", str(ROOT / "requirements.txt"), "--target", str(OUT),
                    "--platform", "manylinux2014_x86_64", "--only-binary=:all:", "--python-version", "3.12", "--implementation", "cp"], check=True)
    shutil.copytree(ROOT / "src" / "zariya", OUT / "zariya", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    for folder in ("al_noor_traders", "al_noor_full_500", "al_noor_full_5000", "bilal_store_network", "madina_electric"):  # fictional sample sets
        shutil.copytree(ROOT / "sample_data" / folder, OUT / "zariya" / "samples" / folder,
                        ignore=shutil.ignore_patterns("answer_key.json"))
    z = ROOT / "build" / "lambda.zip"
    z.unlink(missing_ok=True)
    with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as zf:
        for f in sorted(OUT.rglob("*")):
            if f.is_file() and "__pycache__" not in f.parts:
                zi = zipfile.ZipInfo(str(f.relative_to(OUT)).replace("\\", "/"), date_time=(2026, 1, 1, 0, 0, 0))  # reproducible hash
                zi.external_attr = 0o644 << 16
                zi.compress_type = zipfile.ZIP_DEFLATED
                zf.writestr(zi, f.read_bytes())
    print(z, z.stat().st_size // 1024, "KiB")


if __name__ == "__main__":
    main()
