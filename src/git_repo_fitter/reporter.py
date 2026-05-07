"""
报告生成模块

核心功能：生成瘦身报告和日志记录。

为什么需要详细报告：
- 瘦身是破坏性操作，用户需要知道具体做了什么
- 报告可以作为操作记录保存
- 日志有助于问题排查和审计
"""

import logging
from datetime import datetime
from pathlib import Path

from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from .models import CleanupResult, RemoteStatus, ScanResult
from .checker import format_remote_warning

console = Console()


def setup_logging(repo_path: Path, log_file: str, log_level: str) -> logging.Logger:
    """
    设置日志记录

    Args:
        repo_path: 仓库路径
        log_file: 日志文件名（相对于仓库目录）
        log_level: 日志级别

    Returns:
        配置好的 Logger 对象
    """
    log_path = repo_path / log_file

    # 创建 logger
    logger = logging.getLogger("git-repo-fitter")
    logger.setLevel(getattr(logging, log_level.upper(), logging.INFO))

    # 文件处理器
    file_handler = logging.FileHandler(log_path, encoding="utf-8")
    file_handler.setLevel(logging.DEBUG)
    file_formatter = logging.Formatter(
        "%(asctime)s - %(levelname)s - %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    file_handler.setFormatter(file_formatter)
    logger.addHandler(file_handler)

    return logger


def format_size(size: int) -> str:
    """格式化文件大小为人类可读格式"""
    for unit in ["B", "KB", "MB", "GB"]:
        if size < 1024:
            return f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} TB"


def print_scan_result(result: ScanResult) -> None:
    """
    打印扫描结果

    使用 rich 库生成美观的表格输出。
    """
    console.print()
    console.print(
        Panel.fit(
            f"[bold blue]扫描结果[/bold blue]\n"
            f"仓库: {result.repo_path}",
            title="Git 仓库瘦身工具",
        )
    )

    # 统计信息
    stats_table = Table(show_header=False, box=None)
    stats_table.add_column("key", style="cyan")
    stats_table.add_column("value", style="white")

    stats_table.add_row("总 blob 数量", f"{result.total_blobs:,}")
    stats_table.add_row("当前 HEAD blob 数量", f"{result.current_blobs:,}")
    stats_table.add_row("只存在于历史中的 blob", f"{result.deleted_blobs:,}")
    stats_table.add_row("候选大文件数量", str(len(result.files)))
    stats_table.add_row("候选文件总大小", format_size(result.total_size))

    console.print()
    console.print(stats_table)

    # 候选文件列表
    if result.files:
        console.print()
        console.print("[bold]候选大文件（按大小降序）:[/bold]")

        file_table = Table(show_header=True, header_style="bold magenta")
        file_table.add_column("#", style="dim", width=4)
        file_table.add_column("文件路径", style="cyan")
        file_table.add_column("大小", justify="right", style="yellow")
        file_table.add_column("删除时间", style="dim")

        for i, file_info in enumerate(result.files, 1):
            date_str = file_info.deleted_at_date or "未知"
            file_table.add_row(
                str(i),
                file_info.path,
                file_info.size_human,
                date_str,
            )

        console.print(file_table)
    else:
        console.print()
        console.print("[green]✓ 没有发现只存在于历史中的大文件[/green]")


def print_remote_status(status: RemoteStatus) -> None:
    """打印远程状态"""
    console.print()
    console.print("[bold]远程仓库状态:[/bold]")
    console.print(format_remote_warning(status))


def print_preview(
    files: list[str],
    estimated_savings: int,
) -> None:
    """
    打印预览信息

    在 dry-run 模式下显示将要执行的操作。
    """
    console.print()
    console.print(
        Panel.fit(
            f"[bold yellow]预览模式[/bold yellow]\n"
            f"以下是将要执行的操作，不会实际修改仓库",
            title="Dry Run",
        )
    )

    console.print()
    console.print(f"[bold]将要删除的文件 ({len(files)} 个):[/bold]")
    for file in files:
        console.print(f"  - {file}")

    console.print()
    console.print(f"[bold]预计节省空间:[/bold] {format_size(estimated_savings)}")


def print_cleanup_result(result: CleanupResult) -> None:
    """打印清理结果"""
    console.print()

    if result.success:
        console.print(
            Panel.fit(
                f"[bold green]瘦身成功！[/bold green]\n"
                f"删除了 {len(result.files_removed)} 个文件",
                title="完成",
            )
        )

        # 大小对比
        size_table = Table(show_header=False, box=None)
        size_table.add_column("key", style="cyan")
        size_table.add_column("value", style="white")

        size_table.add_row("瘦身前大小", format_size(result.size_before))
        size_table.add_row("瘦身后大小", format_size(result.size_after))
        size_table.add_row("节省空间", f"[bold green]{result.size_saved_human}[/bold green]")

        console.print()
        console.print(size_table)

        console.print()
        console.print("[bold]删除的文件:[/bold]")
        for file in result.files_removed:
            console.print(f"  - {file}")

        console.print()
        console.print(
            "[yellow]提示: 瘦身后的仓库需要 force push 到远程:[/yellow]\n"
            "  git push --force-with-lease"
        )
    else:
        console.print(
            Panel.fit(
                f"[bold red]瘦身失败[/bold red]\n"
                f"{result.error_message}",
                title="错误",
            )
        )


def generate_report_file(
    repo_path: Path,
    scan_result: ScanResult,
    cleanup_result: CleanupResult,
    log_file: str,
) -> Path:
    """
    生成报告文件

    将详细的瘦身报告保存到文件，便于后续查看和审计。

    Returns:
        报告文件路径
    """
    report_path = repo_path / f".git-repo-fitter-report-{datetime.now().strftime('%Y%m%d-%H%M%S')}.txt"

    with open(report_path, "w", encoding="utf-8") as f:
        f.write("Git 仓库瘦身报告\n")
        f.write("=" * 50 + "\n\n")

        f.write(f"仓库路径: {repo_path}\n")
        f.write(f"执行时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n\n")

        f.write("扫描统计:\n")
        f.write(f"  - 总 blob 数量: {scan_result.total_blobs}\n")
        f.write(f"  - 当前 HEAD blob: {scan_result.current_blobs}\n")
        f.write(f"  - 只存在于历史中: {scan_result.deleted_blobs}\n\n")

        f.write("删除的文件:\n")
        for file in cleanup_result.files_removed:
            f.write(f"  - {file}\n")
        f.write("\n")

        f.write("大小变化:\n")
        f.write(f"  - 瘦身前: {format_size(cleanup_result.size_before)}\n")
        f.write(f"  - 瘦身后: {format_size(cleanup_result.size_after)}\n")
        f.write(f"  - 节省: {cleanup_result.size_saved_human}\n")

    return report_path
