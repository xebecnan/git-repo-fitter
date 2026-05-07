"""
CLI 入口模块

核心功能：解析命令行参数、整合所有模块、执行主流程。

为什么使用 click：
- 比 argparse 更简洁的 API
- 自动生成帮助信息
- 支持子命令和参数验证
- 广泛使用，文档完善

为什么使用 rich：
- 提供美观的终端输出
- 支持表格、进度条、语法高亮
- 交互式选择界面
"""

from pathlib import Path

import click
import yaml
from rich.console import Console
from rich.prompt import Prompt

from .checker import check_remote_status
from .cleaner import clean_specific_blobs, estimate_space_savings
from .models import Config, RemoteSyncStatus
from .reporter import (
    print_cleanup_result,
    print_preview,
    print_remote_status,
    print_scan_result,
    setup_logging,
    generate_report_file,
)
from .scanner import scan_deleted_large_files

console = Console()


def load_config(config_path: Path | None, repo_path: Path | None) -> Config:
    """
    加载配置

    配置来源优先级：
    1. 命令行指定的配置文件
    2. 当前目录的 config.yaml
    3. 默认配置

    Args:
        config_path: 命令行指定的配置文件路径
        repo_path: 命令行指定的仓库路径

    Returns:
        Config 对象
    """
    # 尝试加载配置文件
    config_data = {}

    if config_path and config_path.exists():
        with open(config_path, encoding="utf-8") as f:
            config_data = yaml.safe_load(f) or {}
    else:
        # 尝试当前目录的 config.yaml
        default_config = Path("config.yaml")
        if default_config.exists():
            with open(default_config, encoding="utf-8") as f:
                config_data = yaml.safe_load(f) or {}

    # 命令行参数覆盖配置文件
    if repo_path:
        if "repo" not in config_data:
            config_data["repo"] = {}
        config_data["repo"]["path"] = str(repo_path)

    # 如果没有指定路径，使用当前目录
    if "repo" not in config_data or "path" not in config_data.get("repo", {}):
        if "repo" not in config_data:
            config_data["repo"] = {}
        config_data["repo"]["path"] = "."

    return Config.from_dict(config_data)


def validate_repo(repo_path: Path) -> bool:
    """
    验证是否为有效的 git 仓库

    检查 .git 目录是否存在，确保我们在正确的位置操作。
    """
    git_dir = repo_path / ".git"
    if not git_dir.exists():
        console.print(f"[red]错误: {repo_path} 不是 git 仓库（找不到 .git 目录）[/red]")
        return False
    return True


def select_files(files: list) -> list[str]:
    """
    交互式文件选择

    让用户选择要删除的文件。支持：
    - 输入序号选择单个文件
    - 输入范围（如 1-5）选择多个
    - 输入 'all' 选择全部
    - 输入 'q' 取消

    Returns:
        选择的文件路径列表
    """
    if not files:
        return []

    console.print()
    console.print("[bold]请选择要删除的文件:[/bold]")
    console.print("  输入序号（如 1,3,5），范围（如 1-5），'all' 全选，'q' 取消")

    while True:
        choice = Prompt.ask("选择", default="q")

        if choice.lower() == "q":
            return []

        if choice.lower() == "all":
            return [f.path for f in files]

        selected_indices = set()

        # 解析输入
        parts = choice.split(",")
        for part in parts:
            part = part.strip()
            if "-" in part:
                # 范围选择
                try:
                    start, end = part.split("-")
                    for i in range(int(start), int(end) + 1):
                        if 1 <= i <= len(files):
                            selected_indices.add(i - 1)
                except ValueError:
                    console.print(f"[red]无效的范围: {part}[/red]")
                    continue
            else:
                # 单个选择
                try:
                    idx = int(part)
                    if 1 <= idx <= len(files):
                        selected_indices.add(idx - 1)
                    else:
                        console.print(f"[red]序号 {idx} 超出范围[/red]")
                except ValueError:
                    console.print(f"[red]无效的输入: {part}[/red]")
                    continue

        if selected_indices:
            selected_files = [files[i].path for i in sorted(selected_indices)]
            console.print(f"\n[green]已选择 {len(selected_files)} 个文件:[/green]")
            for f in selected_files:
                console.print(f"  - {f}")
            return selected_files


@click.command()
@click.argument(
    "repo_path",
    type=click.Path(exists=True, path_type=Path),
    required=False,
    default=None,
)
@click.option(
    "-c", "--config",
    "config_path",
    type=click.Path(exists=True, path_type=Path),
    help="配置文件路径",
)
@click.option(
    "--dry-run",
    is_flag=True,
    help="预览模式，只显示将要执行的操作，不实际修改",
)
@click.option(
    "-t", "--threshold",
    "size_threshold",
    type=int,
    default=0,
    help="大文件阈值（字节），0 表示不限制",
)
@click.option(
    "-n", "--top-n",
    "top_n",
    type=int,
    default=20,
    help="显示前 N 个候选文件",
)
@click.option(
    "--yes", "-y",
    "skip_confirm",
    is_flag=True,
    help="跳过确认，直接执行（危险！）",
)
@click.version_option(version="0.1.0", prog_name="git-repo-fitter")
def main(
    repo_path: Path | None,
    config_path: Path | None,
    dry_run: bool,
    size_threshold: int,
    top_n: int,
    skip_confirm: bool,
) -> None:
    """
    Git 仓库瘦身工具

    查找并删除 git 仓库中「当前版本已删除、只存在历史中」的大文件。

    \b
    示例:
      # 扫描当前目录的仓库
      git-repo-fitter

      # 指定仓库路径
      git-repo-fitter /path/to/repo

      # 使用配置文件
      git-repo-fitter --config config.yaml

      # 预览模式
      git-repo-fitter --dry-run

      # 指定大文件阈值
      git-repo-fitter --threshold 10485760  # 10MB
    """
    # 加载配置
    config = load_config(config_path, repo_path)

    # 命令行参数覆盖配置文件
    if size_threshold > 0:
        config.scan.size_threshold = size_threshold
    if top_n != 20:
        config.scan.top_n = top_n

    # 验证仓库
    if not validate_repo(config.repo.path):
        raise SystemExit(1)

    # 设置日志
    logger = setup_logging(
        config.repo.path,
        config.output.log_file,
        config.output.log_level,
    )
    logger.info(f"开始扫描仓库: {config.repo.path}")

    # 1. 远程检查
    if config.repo.check_remote:
        remote_status = check_remote_status(config.repo.path)
        print_remote_status(remote_status)

        # 如果远程未同步，根据配置处理
        if remote_status.has_remote and remote_status.sync_status != RemoteSyncStatus.SYNCED:
            if not skip_confirm:
                if config.repo.remote_unsync_action.value == "abort":
                    console.print("[red]中止操作。请先同步远程仓库或使用 --yes 跳过此检查[/red]")
                    raise SystemExit(1)
                else:
                    confirm = Prompt.ask(
                        "远程仓库未同步，是否继续？",
                        default="n",
                        choices=["y", "n"],
                    )
                    if confirm.lower() != "y":
                        console.print("已取消操作")
                        raise SystemExit(0)

    # 2. 扫描大文件
    logger.info("开始扫描大文件")
    scan_result = scan_deleted_large_files(config.repo.path, config.scan)
    print_scan_result(scan_result)

    if not scan_result.files:
        console.print("\n[green]没有发现需要清理的大文件，退出[/green]")
        raise SystemExit(0)

    # 3. 用户选择文件
    if not skip_confirm:
        selected_files = select_files(scan_result.files)
    else:
        # 非交互模式，选择所有文件
        selected_files = [f.path for f in scan_result.files]

    if not selected_files:
        console.print("\n没有选择任何文件，退出")
        raise SystemExit(0)

    # 获取选中文件对应的 blob SHA
    # 建立 path -> FileInfo 的映射
    path_to_info = {f.path: f for f in scan_result.files}
    selected_blob_shas = [path_to_info[p].blob_sha for p in selected_files if p in path_to_info]

    # 4. 预览或执行
    estimated_savings = estimate_space_savings(config.repo.path, selected_blob_shas)

    if dry_run:
        print_preview(selected_files, estimated_savings)
        raise SystemExit(0)

    # 确认执行
    if not skip_confirm:
        print_preview(selected_files, estimated_savings)
        confirm = Prompt.ask(
            "\n确认执行瘦身？此操作不可逆！",
            default="n",
            choices=["y", "n"],
        )
        if confirm.lower() != "y":
            console.print("已取消操作")
            raise SystemExit(0)

    # 5. 执行瘦身
    logger.info(f"开始删除 blob: {selected_blob_shas}")
    cleanup_result = clean_specific_blobs(
        config.repo.path,
        selected_blob_shas,
        config.cleanup,
        dry_run=False,
    )

    # 6. 打印结果
    print_cleanup_result(cleanup_result)
    logger.info(f"瘦身完成: {cleanup_result.size_saved_human}")

    # 7. 生成报告文件
    if config.output.verbose_report:
        report_path = generate_report_file(
            config.repo.path,
            scan_result,
            cleanup_result,
            config.output.log_file,
        )
        console.print(f"\n详细报告已保存到: {report_path}")


if __name__ == "__main__":
    main()
