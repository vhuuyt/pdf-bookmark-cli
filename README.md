# pdf-bookmark-cli

无界面的 PDF 书签工具，供 AI、脚本和终端调用。独立于 [pdf-bookmark-editor](https://github.com/vhuuyt/pdf-bookmark-editor)，不依赖 Qt，也不修改旧工具。

## 安装

Python 3.10+：

```sh
pip install git+https://github.com/vhuuyt/pdf-bookmark-cli.git
pdf-bookmark --help
```

也可在源码目录 `pip install .`，或安装 PyMuPDF 后运行 `python pdf_bookmark_cli.py ...`。

## AI 调用约定

- 标题逐字保留。**不剥离、不生成编号**；`1.1 数据视图` 不会被改成 `8.1 数据视图`。
- `level` 从 **1** 开始，首条必须为 1，向下每次最多增加一级。兄弟节点可跳回任意上层。
- `page` 是从 **1** 开始的 PDF 物理页，不是书上印刷页。
- `info`、`validate`、`apply` 成功时 stdout 为单行 UTF-8 JSON；`export` 输出 JSON 或 CSV 数据。
- 错误写 stderr：`{"ok":false,"error":{"code":"...","message":"..."}}`。退出码 0 成功、2 参数/数据校验失败、1 文件/PDF 操作失败。`--help` 和 `--version` 为普通文本。
- 默认只读；写操作必须指定新输出路径或明确 `--in-place`。已存在的输出一律拒绝覆盖。
- 不联网，不调用 AI，不进行 OCR，也不猜测章节结构。AI 根据目录生成数据，再交给工具校验和写入。

## 工作流

```sh
pdf-bookmark info book.pdf
pdf-bookmark export book.pdf > bookmarks.json
pdf-bookmark export book.pdf --format csv > bookmarks.csv
pdf-bookmark validate book.pdf --bookmarks edited.json
pdf-bookmark apply book.pdf --bookmarks edited.json --output organized.pdf --dry-run
pdf-bookmark apply book.pdf --bookmarks edited.json --output organized.pdf
pdf-bookmark export organized.pdf
```

JSON 输入可以是数组，或 `export` 输出的含 `bookmarks` 数组的对象：

```json
[
  {"level": 1, "title": "前言", "page": 7},
  {"level": 1, "title": "第1章 引言", "page": 30},
  {"level": 2, "title": "1.1 数据库系统的应用", "page": 30},
  {"level": 2, "title": "1.3 数据视图", "page": 33},
  {"level": 3, "title": "1.3.1 数据抽象", "page": 33}
]
```

每条必须恰有 `level`、`title`、`page`。CSV 使用 `level,title,page`，也接受旧工具导出的 UTF-8 BOM 与中文表头 `层级,标题,页码`；层级仍须从 1 开始。输入支持 `--bookmarks - --format json` 或 `--format csv` 从 stdin 读取。JSON/CSV 中逗号、中文与标题空格均保留。

### 印刷页偏移

印刷第 1 页对应 PDF 第 30 页时，输入印刷页码并加 29：

```sh
pdf-bookmark apply book.pdf --bookmarks printed-pages.csv --page-offset 29 --output organized.pdf
```

偏移后每个页码必须位于 PDF 范围内。允许页码重复或倒序，工具不擅自重排目录。复杂的分段偏移由调用者先转换为物理页码。

### 明确覆盖、清空和密码

```sh
pdf-bookmark apply book.pdf --bookmarks edited.json --in-place
pdf-bookmark apply book.pdf --bookmarks empty.json --allow-empty --output cleared.pdf
pdf-bookmark info protected.pdf --password-env PDF_PASSWORD
```

`--in-place` 不自动备份，请先保留原件。空书签列表默认拒绝，只有 `--allow-empty` 才允许清空。密码从指定环境变量读取，不放命令行参数中。

## 文件安全与范围

写入采用同目录临时副本及增量更新，不重编码、压缩或重建页面。完整原文件字节保留在新文件前缀；旧大纲历史也可能保留，**不用于安全删除敏感数据**。写后重新打开核对页数及全部标题、层级、页码，再原子安装结果。失败时清理临时文件；原地替换前检查源文件是否发生变化。非原地输出使用硬链接原子安装且不覆盖，文件系统必须支持硬链接。

只管理内部页码书签。导出遇到网址、远程文件或无目标节点会明确报错，避免静默丢失目标。导入替换全部大纲；旧书签颜色、字体样式、精确坐标和展开状态不在交换格式内。新书签跳到页面顶部，默认仅展开顶层。含签名字段或不能增量保存的 PDF 拒绝修改，不提供破坏签名的隐式降级。

## 开发验证

```sh
python -B -m unittest discover -s tests -v
```

测试使用临时生成的小 PDF，覆盖中文/编号保留、CSV/JSON/stdin、页码偏移、层级非法、输出防覆盖、原地替换、清空、密码及页面渲染不变；不包含任何教材文件。

参考旧项目的 PyMuPDF 大纲读写思路，本项目独立实现。项目代码 MIT；PyMuPDF 的许可条件独立适用，分发或商业集成前请查看其 AGPL/商业许可。
