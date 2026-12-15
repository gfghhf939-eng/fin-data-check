"""从仓库源码和本机 PyYAML 生成可离线运行的 Web 单文件版。"""
from importlib.metadata import distribution
from pathlib import Path
from tempfile import TemporaryDirectory
import shutil
import zipapp

ROOT = Path(__file__).resolve().parents[1]


def build() -> Path:
    target = ROOT / "dist" / "fin-data-check-web.pyz"
    target.parent.mkdir(exist_ok=True)
    pyyaml = distribution("PyYAML")
    license_path = next(
        (p for p in (pyyaml.files or []) if p.name == "LICENSE" and ".dist-info" in str(p)), None
    )
    if not license_path:
        raise RuntimeError("找不到 PyYAML 许可证，请从 PyPI 安装 PyYAML 后再打包。")
    with TemporaryDirectory() as tmp:
        stage = Path(tmp)
        package = ROOT / "fin_data_check"
        # 只收录代码和指定资源，不打包用户配置、数据库、虚拟环境或平台专用扩展。
        for pattern in ("*.py", "demo.yaml", "report.css", "report.js",
                        "static/*.js", "static/*.html", "static/*.css"):
            for src in package.glob(pattern):
                dest = stage / src.relative_to(ROOT)
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(src, dest)
        (stage / "yaml").mkdir()
        for src in Path(pyyaml.locate_file("yaml")).glob("*.py"):
            shutil.copyfile(src, stage / "yaml" / src.name)
        shutil.copyfile(pyyaml.locate_file(license_path), stage / "PyYAML-LICENSE")
        shutil.copyfile(ROOT / "LICENSE", stage / "LICENSE")
        (stage / "__main__.py").write_text(
            'import sys\nfrom fin_data_check.cli import main\n'
            'raise SystemExit(main(["web", "--port", "0", *sys.argv[1:]]))\n',
            encoding="utf-8",
        )
        zipapp.create_archive(stage, target=target, compressed=True)
    return target


if __name__ == "__main__":
    print(build())
