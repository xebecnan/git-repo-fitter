# Git 仓库瘦身工具

一个 CLI 工具，用于查找并删除 Git 仓库历史中的大文件，从而减少仓库占用的磁盘空间。

## 问题背景

Git 仓库在使用过程中可能会积累一些大文件，即使这些文件在当前版本中已被删除，它们仍然存在于 Git 历史中，占用大量磁盘空间。这会导致：

- 克隆仓库变慢
- 占用过多磁盘空间
- CI/CD 流程变慢

本工具可以找出这些「只存在于历史中」的大文件，并通过重写历史来彻底删除它们。

## 安装

### 前置要求

- Python 3.9+
- [git-filter-repo](https://github.com/newren/git-filter-repo)（用于重写历史）

安装 git-filter-repo：

```bash
# macOS
brew install git-filter-repo

# Linux (Debian/Ubuntu)
apt install git-filter-repo

# 或使用 pip
pip install git-filter-repo
```

### 安装本工具

```bash
# 克隆仓库
git clone <repo-url>
cd git-repo-fitter

# 创建虚拟环境并安装
uv venv
source .venv/bin/activate
pip install -e .
```

## 使用方法

### 基本用法

```bash
# 扫描当前目录的仓库
git-repo-fitter

# 指定仓库路径
git-repo-fitter /path/to/repo

# 使用配置文件
git-repo-fitter --config config.yaml
```

### 预览模式

在执行瘦身前，强烈建议先使用 `--dry-run` 预览将要执行的操作：

```bash
git-repo-fitter --dry-run
```

这会显示：
- 将要删除的文件列表
- 预计节省的空间
- 但不会实际修改仓库

### 指定参数

```bash
# 指定大文件阈值（字节）
git-repo-fitter --threshold 10485760  # 10MB

# 显示更多候选文件
git-repo-fitter --top-n 50

# 跳过确认（危险！）
git-repo-fitter --yes
```

## 配置文件

复制示例配置文件并根据需要修改：

```bash
cp config.yaml.example config.yaml
```

配置文件说明：

```yaml
repo:
  # 仓库路径（必填）
  path: /path/to/your/repo

  # 是否检查远程状态
  check_remote: true

  # 远程未同步时的行为：warn（警告继续）| abort（中止）
  remote_unsync_action: warn

scan:
  # 大文件阈值（字节），0 表示不限制，使用智能推荐
  size_threshold: 0

  # 智能推荐时显示的候选文件数量
  top_n: 20

  # 排除的文件模式（glob）
  exclude_patterns:
    - "*.md"
    - ".github/*"

cleanup:
  # 是否自动执行 git gc
  auto_gc: true

  # gc 的参数
  gc_options: "--prune=now --aggressive"

output:
  # 日志级别：debug | info | warning | error
  log_level: info

  # 日志文件路径（相对于仓库目录）
  log_file: .git-repo-fitter.log

  # 是否显示详细的瘦身报告
  verbose_report: true
```

## 工作流程

```
1. 解析配置 → 验证仓库路径
2. 远程检查 → 警告未同步状态
3. 扫描大文件 → 显示候选列表
4. 用户选择 → 交互式多选
5. 预览确认 → 显示预计效果
6. 执行瘦身 → 调用 git-filter-repo
7. 生成报告 → 记录操作详情
```

## 注意事项

### 关于远程仓库

本工具会重写 Git 历史，这意味着：

- 瘦身后需要使用 `git push --force-with-lease` 强制推送
- 其他协作者需要重新克隆仓库
- 建议在执行前通知团队成员

### 关于备份

虽然工具会生成详细日志，但建议：

- 在执行前创建仓库备份
- 或使用 `git bundle` 创建备份文件：
  ```bash
  git bundle create backup.bundle --all
  ```

### 关于误删

如果误删了需要的文件：

- 可以从备份恢复
- 或从其他协作者的仓库恢复

## 示例输出

```
╭───────── Git 仓库瘦身工具 ──────────╮
│ 扫描结果                            │
│ 仓库: /path/to/repo                 │
╰─────────────────────────────────────╯

 总 blob 数量           1250
 当前 HEAD blob 数量    980
 只存在于历史中的 blob  270
 候选大文件数量         5
 候选文件总大小         156.2 MB

候选大文件（按大小降序）:
┏━━━━┳━━━━━━━━━━━━━━━━━━━━┳━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━━━━━┓
┃ #  ┃ 文件路径           ┃      大小 ┃ 删除时间               ┃
┡━━━━╇━━━━━━━━━━━━━━━━━━━━╇━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━━━━┩
│ 1  │ data/large.csv     │  80.5 MB │ 2024-01-15 10:30:00    │
│ 2  │ assets/video.mp4   │  45.2 MB │ 2024-02-20 14:22:00    │
│ 3  │ build/output.tar   │  20.1 MB │ 2024-03-10 09:15:00    │
│ 4  │ logs/debug.log     │   6.8 MB │ 2024-03-15 16:45:00    │
│ 5  │ temp/cache.bin     │   3.6 MB │ 2024-04-01 11:00:00    │
└────┴────────────────────┴──────────┴────────────────────────┘
```

## 开发

### 运行测试

```bash
pip install -e ".[dev]"
pytest
```

### 项目结构

```
git-repo-fitter/
├── src/git_repo_fitter/
│   ├── cli.py        # CLI 入口
│   ├── scanner.py    # 大文件扫描
│   ├── cleaner.py    # 历史清理
│   ├── checker.py    # 远程检查
│   ├── reporter.py   # 报告生成
│   └── models.py     # 数据模型
├── config.yaml.example
├── pyproject.toml
└── README.md
```

## 许可证

MIT License
