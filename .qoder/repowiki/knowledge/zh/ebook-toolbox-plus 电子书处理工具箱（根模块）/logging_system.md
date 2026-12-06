## 使用的框架与工具

本项目未引入第三方日志库（如 loguru、structlog）。整个 Python 侧的日志仅使用 Python 标准库 `logging` 模块，集中在 `download_from_zlibrary_booklist.py` 中的 `setup_logging(save_dir)` 函数完成初始化；其他调用方通过 `logging.getLogger('zlibrary_downloader')` 统一取得同一个命名 logger。

Web API 层（`web_api.py`）在新增下载入队与历史记录接口后仍**不导入 logging**：该文件导入 fastapi、pydantic、env_config、`zlibrary_download_manager.DownloadManager` 等，但不 `import logging`；所有用户反馈一律通过 `JSONResponse` 或 `print()` 返回/输出（例如 "开始执行: ..."、"已跳过索引更新（使用历史索引）"、"剪贴板中未找到《》标记的书名"、"发生异常: {e}" 等），不属于 `zlibrary_downloader` logger 体系。

异步 Z-Library 客户端模块（`zlibrary_async.py`、`zlibrary_transport.py`、`zlibrary_runtime.py`、`zlibrary_async_dom.py`）在当前版本中使用内置 print 或自定义错误处理进行输出，也未接入 `zlibrary_downloader` logger。因此实际仅有 `download_from_zlibrary_booklist.py` 中的工作编排层暴露了统一的日志门面。

## 关键文件

- `download_from_zlibrary_booklist.py`：仓库中唯一的 `setup_logging(save_dir)` 定义，是整个 Python 侧 `logging` 配置的唯一权威来源。
- `tests/test_zlibrary_booklist_workflow.py` 等测试：不经过 `setup_logging`，因此不会生成日志文件，避免在 CI 环境中产生额外产物；部分测试通过自行赋值 `downloader.logger = self._LoggerStub()` 覆盖 logger 实例。
- `web_api.py`：FastAPI 后端，导入 `zlibrary_async.ZlibClient` 与 `zlibrary_download_manager.DownloadManager`，但**不导入 logging**，不参与集中式日志体系。

## 架构与约定

`setup_logging(save_dir)` 是本项目日志体系的入口函数，位于 `download_from_zlibrary_booklist.py`，其流程如下：

1. 通过 `logging.getLogger('zlibrary_downloader')` 获取命名 logger；若该 logger 已有处理器（`logger.handlers` 非空），直接返回已配置的实例，实现幂等复用。
2. 在 `save_dir / 'logs'` 下创建日志目录（`mkdir(parents=True, exist_ok=True)`）。
3. 以 `f'zlibrary_download_{datetime.now().strftime("%Y%m%d_%H%M%S")}.log'` 命名当日志文件（含时间戳），保证每次运行产生独立文件。
4. 使用 `logging.Formatter('%(asctime)s - %(levelname)s - %(message)s')` 作为统一格式。
5. 注册两个 Handler：
   - `logging.FileHandler(log_file, encoding='utf-8')`
   - `logging.StreamHandler()`（输出到控制台），两者共用同一 formatter。
6. 将 logger 级别设为 `logging.INFO`，并 addHandler 两个 handler。

使用点（均在 `download_from_zlibrary_booklist.py` 内）：
- `BooklistDownloader.__init__` 调用 `self.logger = setup_logging(self.save_dir)` 获得 logger。
- `BooklistDownloader.create` 类方法在解析完 profile 后通过 `downloader.logger.info(...)` 记录用户名、邮箱、今日已下载数、下载上限及剩余配额等信息。
- 同文件末尾的辅助位置再次通过 `logging.getLogger('zlibrary_downloader')` 取得同一个 logger。
- `_render_page_sync` / `parse_booklist` / `download_books` 等方法使用 `self.logger.info/warning/error(...)` 描述页面加载、书籍元素匹配与下载结果。

## 约定与约束

- **日志门面固定**：需要记录日志的位置必须使用 `logging.getLogger('zlibrary_downloader')` 获取 logger，或通过对象上的 `self.logger` 属性（由 `setup_logging` 注入），以避免产生孤儿日志对象。
- **单次配置幂等**：`setup_logging` 通过检查 `logger.handlers` 判定是否已经初始化，重复调用不会追加多个 FileHandler，也不会重复创建日志文件。
- **日志文件位置**：始终写入任务根目录下的 `logs/` 子目录，文件名以 `zlibrary_download_YYYYMMDD_HHMMSS.log` 形式组织。
- **编码与格式**：FileHandler 强制使用 `encoding='utf-8'`；格式化字符串为 `'%(asctime)s - %(levelname)s - %(message)s'`，不含结构化字段，仅含时间、级别和消息文本。
- **最低级别为 INFO**：`logger.setLevel(logging.INFO)` 生效，DEBUG 级别的消息会被丢弃。
- **Web API 层不在日志体系内**：`web_api.py` 不导入 `logging`，不接入 `zlibrary_downloader` logger，其运行时消息一律通过 FastAPI 响应体或 `print()` 输出；异步 Z-Library 客户端同样直接使用 print，二者均未改造为使用共享 logger。
- **测试隔离**：测试不经过 `setup_logging`，不会在磁盘生成日志文件，并在需要时通过赋值 `_LoggerStub()` 来替换 logger。