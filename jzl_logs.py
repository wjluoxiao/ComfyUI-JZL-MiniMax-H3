"""JZL 统一日志：线程安全写出 + 屏蔽 `\\r` 型进度条。

**为什么需要它**：云机上 ComfyUI 的控制台是「网络管道 + 日志转发」，日志按 `\\n` 切行。
tqdm 的进度条只用 `\\r` 回车不换行，几百次刷新会被当成**同一行**不停追加 →
变成一条几十万字符的超长行，日志面板反复重绘就卡顿甚至卡死；字节数还能超过
管道缓冲（Linux 默认 64KB），读端一慢，写端 `write()` 直接阻塞 → 生成线程停住。

用法：
    from . import jzl_logs as _log
    _log.info("普通信息（JZL_LOG_QUIET=1 时不显示）")
    _log.key("关键信息 / 耗时（总是显示）")
    with _log.no_cr_progress():      # 期间屏蔽 tqdm 的 \\r 刷新，只留整行
        ...

环境变量：
    JZL_LOG_QUIET=1    连关键信息也压到最少（只留警告/落盘/耗时汇总）
    JZL_LOG_VERBOSE=1  额外显示诊断细节（编码设置、显存、画布复用等；默认关）
"""
import contextlib
import os
import sys
import threading

_LOCK = threading.RLock()
_QUIET_ENV = "JZL_LOG_QUIET"
_TRUE = {"1", "true", "yes", "on"}


def verbose():
    """是否显示诊断细节（默认不显示：只留耗时与关键信息）。"""
    return str(os.environ.get("JZL_LOG_VERBOSE", "")).strip().lower() in _TRUE


def quiet():
    """是否处于「安静模式」（只显示关键信息）。"""
    return str(os.environ.get(_QUIET_ENV, "")).strip().lower() in _TRUE


def is_tty():
    """stdout 是不是真终端。云机/管道/docker 下为 False，那时不要用 `\\r` 进度条。"""
    try:
        return bool(sys.stdout.isatty())
    except Exception:
        return False


def log(msg=""):
    """整行写出（线程安全）：一次 write + 一次 flush，永不与其他线程的日志交错。"""
    text = "" if msg is None else str(msg)
    if not text.endswith("\n"):
        text += "\n"
    with _LOCK:
        try:
            stream = sys.stdout
            stream.write(text)
            stream.flush()
        except Exception:
            try:
                print(text, end="")
            except Exception:
                pass


def key(msg=""):
    """关键信息：耗时、阶段完成、落盘路径、警告/错误 —— 任何时候都显示。"""
    log(msg)


def progress_line(text, done=False):
    """原地刷新的进度条整行（以 `\\r` 开头，`done=True` 时补换行收尾）。

    为什么这样写是安全的：ComfyUI 的 ``LogInterceptor.write`` 会把「以 \\r 开头」的写入
    合并进上一条日志（``logs.pop()`` 再 append），所以控制台里是原地滚动的进度条，
    网页日志面板里也只有一行；不带 \\r 的普通日志完全不受影响。
    单行长度固定（约 70 字符），不会出现「几十万字符的超长行撑死管道」。
    """
    with _LOCK:
        try:
            stream = sys.stdout
            stream.write("\r" + ("" if text is None else str(text)) + ("\n" if done else ""))
            stream.flush()
        except Exception:
            pass


def info(msg=""):
    """诊断细节：默认不显示，只有 JZL_LOG_VERBOSE=1 时才打（保持控制台只留耗时与关键信息）。"""
    if not verbose():
        return
    log(msg)


class _CRFilter:
    """包一层 stdout/stderr：丢掉只含 `\\r` 的进度刷新，保留完整行。

    `\\r` + 内容            → 丢掉（进度条中间状态）
    `\\r` + 内容 + `\\n`     → 只写最后一个 `\\r` 之后的内容（进度条收尾那一行）
    不含 `\\r`               → 原样透传
    """

    def __init__(self, stream):
        self._stream = stream

    def write(self, text):
        try:
            s = str(text)
        except Exception:
            return 0
        if "\r" not in s:
            return self._stream.write(s) or len(s)
        tail = s.rsplit("\r", 1)[-1]
        if "\n" not in tail:
            return len(s)                     # 纯刷新：丢掉（不写、不阻塞）
        return self._stream.write(tail) or len(tail)

    def writelines(self, lines):
        for ln in lines:
            self.write(ln)

    def flush(self):
        try:
            self._stream.flush()
        except Exception:
            pass

    def __getattr__(self, name):
        return getattr(self._stream, name)


@contextlib.contextmanager
def no_cr_progress():
    """临时屏蔽 `\\r` 型进度条（ComfyUI 的 tokenizer 每条都会新建一条）。

    退出时把最后一次刷新的完整行留下，所以「Generating tokens: 100%|…」这类收尾行仍会显示。
    """
    out, err = sys.stdout, sys.stderr
    fo, fe = _CRFilter(out), _CRFilter(err)
    sys.stdout, sys.stderr = fo, fe
    try:
        yield
    finally:
        try:
            fo.flush()
        except Exception:
            pass
        try:
            fe.flush()
        except Exception:
            pass
        sys.stdout, sys.stderr = out, err
