"""Build miniature packages without a network connection or a real installer."""
import os
import shutil
import subprocess
import tarfile
import zipfile
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]


def wheel(folder, platform, abi="cp310", package="fixture"):
    tag = f"{abi}-{abi}-manylinux2014_{platform}" if platform else "py3-none-any"
    name = f"{package}-1.1-{tag}.whl"
    with zipfile.ZipFile(folder / name, "w") as archive:
        prefix = f"{package}-1.1.dist-info/"
        archive.writestr(prefix + "WHEEL", f"Wheel-Version: 1.0\nTag: {tag}\n")
        archive.writestr(prefix + "METADATA", f"Metadata-Version: 2.1\nName: {package}\nVersion: 1.1\n")
        archive.writestr(prefix + "RECORD", "")
    return name


@pytest.fixture
def build(tmp_path):
    for tool in ("bash", "python3", "tar", "sha256sum"):
        if not shutil.which(tool):
            pytest.skip(f"{tool} unavailable")
    if subprocess.call(["python3", "-m", "pip", "--version"]):
        pytest.skip("package_offline.sh needs python3 -m pip")
    project = tmp_path / "test package"
    wheels = project / "deploy/wheels"
    wheels.mkdir(parents=True)
    shutil.copy2(ROOT / "package_offline.sh", project)
    for relative in ("data/results.db", "data/results.db-wal", "data/sn_captures/test.jpg",
                     "data/ai_reports/test.json", "data/ota/backup/log", "cfg/runtime/state",
                     "cfg/storage_config.json", "data/audio/test.wav", "frontend/dist/index.html",
                     "sn_monitor/data/sn_results/sn_1.jpg", "sn_monitor/data/debug/frame.jpg",
                     "backend/requirements.txt", "oem_cfg_data/A2/fixture.csv"):
        path = project / relative
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_text("fixture==1.1\n")
    for arch in ("amd64", "arm64v8"):
        with tarfile.open(project / f"deploy/mediamtx_v1.8.0_linux_{arch}.tar.gz", "w:gz") as archive:
            archive.add(project / "frontend/dist/index.html", "mediamtx")
    wheel(wheels, "aarch64")
    wheel(wheels, "x86_64", "cp311")
    wheel(wheels, None, package="exceptiongroup")

    def run():
        env = {**os.environ, "PYVER": "310", "PIP_NO_INDEX": "1", "PIP_DISABLE_PIP_VERSION_CHECK": "1",
               "PIP_CONFIG_FILE": os.devnull, "PIP_FIND_LINKS": "", "TMPDIR": str(tmp_path)}
        return subprocess.run(["bash", "package_offline.sh", "amd64"], cwd=project,
                              env=env, text=True, timeout=45, capture_output=True)

    return project, wheels, run


def test_incomplete_wheel_cache_cannot_create_a_successful_package(build):
    project, _, run = build
    assert run().returncode != 0
    assert not list(project.glob("product_test_offline_*.tar.gz"))


def test_mixed_cache_selects_only_target_and_excludes_runtime_data(build):
    project, wheels, run = build
    selected = wheel(wheels, "x86_64")
    result = run()
    assert result.returncode == 0, result.stderr
    with tarfile.open(next(project.glob("product_test_offline_*.tar.gz"))) as archive:
        files = {item.name.removeprefix("./") for item in archive if item.isfile()}
    assert {file for file in files if file.endswith(".whl")} == {
        f"deploy/wheels/{selected}", "deploy/wheels/exceptiongroup-1.1-py3-none-any.whl"
    }
    assert {file for file in files if file.startswith("deploy/mediamtx_")} == {
        "deploy/mediamtx_v1.8.0_linux_amd64.tar.gz"
    }
    assert {file for file in files if file.startswith("data/")} == {"data/audio/test.wav"}
    assert "frontend/dist/index.html" in files
    assert "deploy/OFFLINE_README.txt" in files
    assert not any(file.startswith(("cfg/", "oem_cfg_data/", "sn_monitor/data/")) for file in files)
    assert len(list(wheels.glob("*.whl"))) == 4  # keep other targets available
