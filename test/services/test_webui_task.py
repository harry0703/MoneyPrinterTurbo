import ast
import errno
import os
import re
import threading
import time
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from loguru import logger

from app.models import const
from app.models.schema import VideoParams
from app.services import task as task_service
from app.services import webui_task
from app.utils import logging_utils
from webui.features.tasks import actions, restore_state
from webui.features.tasks import history as task_history
from webui.features.generation import controls, run_view, submission


ROOT_DIR = Path(__file__).parent.parent.parent
WEBUI_MAIN = ROOT_DIR / "webui" / "Main.py"


def _attribute_name(node):
    """把 ``module.function`` 形式的 AST 调用还原为稳定字符串。"""
    names = []
    while isinstance(node, ast.Attribute):
        names.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        names.append(node.id)
    return ".".join(reversed(names))


def _log_record(file_path, message="generation finished"):
    """构造 ``format_log_record`` 需要的最小 loguru 记录。"""
    return {
        "file": SimpleNamespace(name=os.path.basename(file_path), path=file_path),
        "message": message,
    }


def test_generation_controls_submit_background_task_instead_of_blocking_page():
    """
    WebUI 生成按钮不能重新直接调用同步流水线。

    这是 Issue #1120 白屏的核心回归保护：只要完整页面脚本再次阻塞在
    ``tm.start``，用户在生成期间刷新时仍可能收到指向旧渲染树的 delta。
    """
    tree = ast.parse(Path(submission.__file__).read_text(encoding="utf-8"))
    function = next(
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef)
        and node.name == "submit_generation_from_webui"
    )
    calls = {
        _attribute_name(node.func)
        for node in ast.walk(function)
        if isinstance(node, ast.Call)
    }

    assert "webui_task.submit_generation" in calls
    assert "tm.start" not in calls


def test_webui_runtime_config_updates_do_not_use_blocking_writes():
    """
    生成期间的普通控件 rerun 不能重新等待长任务持有的配置锁。

    所有 WebUI 配置写入都必须经过非阻塞 helper；LLM 连接测试和语音试听可
    使用 try lock 快速返回，但页面代码不能直接调用阻塞锁或阻塞保存函数。
    """
    tree = ast.Module(body=[
        node
        for source in sorted(WEBUI_MAIN.parent.rglob("*.py"))
        for node in ast.parse(source.read_text(encoding="utf-8")).body
    ], type_ignores=[])
    calls = {
        _attribute_name(node.func)
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
    }
    assert "config.runtime_config_lock" not in calls
    assert "config.save_config" not in calls
    assert not calls.intersection(
        {
            "config.app.clear",
            "config.app.pop",
            "config.app.setdefault",
            "config.app.update",
            "config.azure.clear",
            "config.azure.pop",
            "config.azure.setdefault",
            "config.azure.update",
            "config.chatterbox.clear",
            "config.chatterbox.pop",
            "config.chatterbox.setdefault",
            "config.chatterbox.update",
            "config.elevenlabs.clear",
            "config.elevenlabs.pop",
            "config.elevenlabs.setdefault",
            "config.elevenlabs.update",
            "config.siliconflow.clear",
            "config.siliconflow.pop",
            "config.siliconflow.setdefault",
            "config.siliconflow.update",
            "config.ui.clear",
            "config.ui.pop",
            "config.ui.setdefault",
            "config.ui.update",
        }
    )

    synchronized_sections = {
        "app",
        "azure",
        "chatterbox",
        "elevenlabs",
        "siliconflow",
        "ui",
    }
    direct_writes = []
    for node in ast.walk(tree):
        targets = []
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        elif isinstance(node, ast.AugAssign):
            targets = [node.target]

        for target in targets:
            if not isinstance(target, ast.Subscript):
                continue
            section = target.value
            if (
                isinstance(section, ast.Attribute)
                and isinstance(section.value, ast.Name)
                and section.value.id == "config"
                and section.attr in synchronized_sections
            ):
                direct_writes.append(node.lineno)

    assert direct_writes == []


def test_webui_delete_keeps_task_state_when_file_removal_fails(tmp_path, monkeypatch):
    """A failed directory removal must leave the task available for retry."""
    task_path = tmp_path / "tasks" / "completed-task"
    task_path.mkdir(parents=True)
    state = SimpleNamespace(
        get_task=MagicMock(
            return_value={"task_id": "completed-task", "state": const.TASK_STATE_COMPLETE}
        ),
        delete_task=MagicMock(),
    )
    remove_directory = MagicMock(side_effect=OSError("video file is locked"))
    monkeypatch.setattr(actions, "_active_generation_tasks", lambda: {})
    monkeypatch.setattr(actions.sm, "state", state)
    monkeypatch.setattr(actions.utils, "task_dir", lambda: str(tmp_path / "tasks"))
    monkeypatch.setattr(actions.shutil, "rmtree", remove_directory)
    monkeypatch.setattr(actions.tm, "is_task_busy", lambda _: False)
    monkeypatch.setattr(actions.tm, "is_task_directory_held", lambda _: False)

    assert actions.delete_task(
        "completed-task", str(task_path), const.TASK_STATE_COMPLETE
    ) is False
    remove_directory.assert_called_once_with(str(task_path))
    state.delete_task.assert_not_called()

    # A worker process that was declared gone but is only paused still holds
    # the directory: nothing is removed until it lets go.
    remove_directory.reset_mock()
    monkeypatch.setattr(actions.tm, "is_task_directory_held", lambda _: True)
    assert actions.delete_task(
        "completed-task", str(task_path), const.TASK_STATE_COMPLETE
    ) is False
    remove_directory.assert_not_called()
    state.delete_task.assert_not_called()


def test_webui_delete_succeeds_when_the_lock_directory_cannot_be_created(tmp_path, monkeypatch):
    """A storage root that is not writable must not make a task undeletable."""
    task_path = tmp_path / "tasks" / "unlockable-task"
    task_path.mkdir(parents=True)
    (task_path / "script.json").write_text("{}", encoding="utf-8")
    state = SimpleNamespace(
        # What a queue worker leaves behind when it could not lock the task.
        get_task=MagicMock(
            return_value={
                "task_id": "unlockable-task",
                "state": const.TASK_STATE_FAILED,
                "failed_stage": "worker",
            }
        ),
        delete_task=MagicMock(),
    )
    monkeypatch.setattr(actions, "_active_generation_tasks", lambda: {})
    monkeypatch.setattr(actions.sm, "state", state)
    monkeypatch.setattr(actions.utils, "task_dir", lambda *_args, **_kwargs: str(tmp_path / "tasks"))
    lock_directory = task_service.task_lock_directory()
    makedirs = os.makedirs

    def refusing_makedirs(name, *args, **kwargs):
        # Root ignores chmod, so raise what a read-only storage root does.
        if os.fspath(name) == lock_directory:
            raise PermissionError(errno.EACCES, "Permission denied", lock_directory)
        return makedirs(name, *args, **kwargs)

    with patch.object(os, "makedirs", refusing_makedirs):
        deleted = actions.delete_task(
            "unlockable-task", str(task_path), const.TASK_STATE_FAILED
        )

    assert deleted is True
    assert not task_path.exists()
    state.delete_task.assert_called_once_with("unlockable-task")


def test_active_task_uses_terminal_state_when_outside_runtime_page(tmp_path, monkeypatch):
    """An active session marker must not hide a finished task past page one."""
    namespace = {
        "_scan_history_tasks": lambda limit: [],
        "_active_generation_tasks": lambda: {
            "new-task": {"subject": "Latest video", "mtime": 1000}
        },
        "_task_state_filter_key": lambda task: (
            "failed" if task["state"] == const.TASK_STATE_FAILED else "processing"
        ),
        "sm": SimpleNamespace(
            state=SimpleNamespace(
                get_all_tasks=lambda page, page_size: (
                    [
                        {
                            "task_id": f"old-{index}",
                            "state": const.TASK_STATE_COMPLETE,
                        }
                        for index in range(50)
                    ],
                    51,
                ),
                get_task=MagicMock(
                    return_value={
                        "task_id": "new-task",
                        "state": const.TASK_STATE_FAILED,
                        "progress": 70,
                    }
                ),
            )
        ),
        "utils": SimpleNamespace(task_dir=lambda: str(tmp_path)),
        "os": os,
        "const": const,
        "logger": MagicMock(),
    }
    for key, value in namespace.items():
        monkeypatch.setattr(task_history, key, value)

    tasks = task_history._collect_task_summaries(limit=20)

    latest = next(task for task in tasks if task["task_id"] == "new-task")
    assert latest["state"] == const.TASK_STATE_FAILED
    assert latest["progress"] == 70
    assert latest["mtime"] == 1000
    namespace["sm"].state.get_task.assert_called_once_with("new-task")


def test_task_summary_tolerates_directory_removed_during_scan(monkeypatch):
    """A concurrent deletion between isdir and stat must not crash the panel."""
    getmtime = MagicMock(side_effect=FileNotFoundError("task directory removed"))
    namespace = {
        "_scan_history_tasks": lambda limit: [],
        "_active_generation_tasks": lambda: {},
        "sm": SimpleNamespace(
            state=SimpleNamespace(
                get_all_tasks=lambda page, page_size: (
                    [{"task_id": "removed-task", "state": const.TASK_STATE_COMPLETE}],
                    1,
                )
            )
        ),
        "utils": SimpleNamespace(task_dir=lambda: "/tasks"),
        "os": SimpleNamespace(
            path=SimpleNamespace(
                join=os.path.join,
                abspath=os.path.abspath,
                normcase=os.path.normcase,
                realpath=os.path.realpath,
                islink=os.path.islink,
                isdir=lambda _path: True,
                getmtime=getmtime,
            )
        ),
        "logger": MagicMock(),
    }
    for key, value in namespace.items():
        monkeypatch.setattr(task_history, key, value)

    tasks = task_history._collect_task_summaries()

    assert tasks[0]["task_id"] == "removed-task"
    assert tasks[0]["mtime"] == 0
    getmtime.assert_called_once_with(os.path.abspath(os.path.join("/tasks", "removed-task")))
    getmtime.reset_mock()
    scan_history = MagicMock(side_effect=AssertionError("history must stay deferred"))
    task_dir = MagicMock(side_effect=AssertionError("storage must stay untouched"))
    monkeypatch.setattr(task_history, "_scan_history_tasks", scan_history)
    namespace["utils"].task_dir = task_dir

    tasks = task_history._collect_task_summaries(include_history=False)

    assert tasks[0]["task_id"] == "removed-task"
    scan_history.assert_not_called()
    task_dir.assert_not_called()
    getmtime.assert_not_called()


@pytest.mark.parametrize(
    ("ui_config", "expected_open_count"),
    [
        ({}, 1),
        ({"open_task_folder_on_completion": True}, 1),
        ({"open_task_folder_on_completion": False}, 0),
    ],
)
@pytest.mark.parametrize(
    ("task_state", "video_count"),
    [
        (const.TASK_STATE_COMPLETE, 1),
        (const.TASK_STATE_COMPLETE, 2),
        (const.TASK_STATE_FAILED, 1),
        (const.TASK_STATE_FAILED, 0),
    ],
)
def test_terminal_task_renders_subject_named_video_download(
    tmp_path, ui_config, expected_open_count, task_state, video_count, monkeypatch,
):
    """The real terminal panel shows downloads with subject-based names."""
    class FakeColumn:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    class FakeStreamlit:
        def __init__(self):
            self.session_state = {}
            self.downloads = []
            self.videos = []
            self.warnings = []
            self.errors = []

        def container(self, **kwargs):
            return FakeColumn()

        def columns(self, count):
            return [FakeColumn() for _ in range(count)]

        def video(self, video_path):
            self.videos.append(video_path)

        def download_button(self, label, data, **kwargs):
            assert callable(data)
            self.downloads.append((label, data, kwargs))

        def warning(self, message):
            self.warnings.append(message)

        def error(self, message):
            self.errors.append(message)

    task_dir = tmp_path / "download-test"
    task_dir.mkdir()
    video_paths = [task_dir / f"final-{index + 1}.mp4" for index in range(video_count)]
    for index, video_path in enumerate(video_paths):
        video_path.write_bytes(f"video-content-{index + 1}".encode())
    fake_st = FakeStreamlit()
    open_task_folder = MagicMock()
    monkeypatch.setattr(actions.utils, "task_dir", lambda: str(tmp_path))
    monkeypatch.setattr(run_view, "st", fake_st)
    monkeypatch.setattr(run_view, "config", SimpleNamespace(ui=ui_config))
    monkeypatch.setattr(run_view, "open_task_folder", open_task_folder)
    monkeypatch.setattr(run_view, "stable_selectbox", lambda label, options, **kwargs: options[-1])
    monkeypatch.setattr(run_view, "_render_generation_logs", lambda *_args, **kwargs: None)
    summary = MagicMock()
    monkeypatch.setattr(run_view, "_render_generation_summary", summary)

    def tr(key):
        return "Video {index} reused {count} source clips." if key == "Batch Material Reuse Warning" else key

    run_view.render_generation_task_snapshot(
        "download-test",
        {
            "state": task_state,
            "progress": 100,
            "videos": [str(path) for path in video_paths],
            "error": "OSError: second encoder failed",
            "warnings": [
                {"code": "batch_materials_reused", "video_index": 2, "count": 3}
            ],
            "video_subject": "A day: in / Shanghai?",
        },
        tr=tr, provider_labels=lambda: {},
    )

    if task_state == const.TASK_STATE_FAILED:
        expected_open_count = 0
        assert fake_st.errors == ["OSError: second encoder failed"]
        assert summary.call_args.kwargs["title"] == "Video Generation Failed"
    else:
        assert fake_st.errors == []
        assert summary.call_args.kwargs["title"] == "Video Generation Completed"
    summary.assert_called_once()
    if not video_count:
        assert fake_st.downloads == []
        assert fake_st.videos == []
        open_task_folder.assert_not_called()
        return
    # Even a multi-video result registers just one preview; all outputs remain
    # independently downloadable with their original index and filename.
    assert fake_st.videos == [str(video_paths[-1])]
    assert fake_st.warnings == ["Video 2 reused 3 source clips."]
    downloads = [(label, data(), kwargs) for label, data, kwargs in fake_st.downloads]
    assert downloads == [
        (
            "Download Video" if video_count == 1 else f"Download Video {index + 1}",
            f"video-content-{index + 1}".encode(),
            {
                "file_name": (
                    "A day in Shanghai.mp4" if video_count == 1
                    else f"A day in Shanghai-{index + 1}.mp4"
                ),
                "mime": "video/mp4",
                "key": f"download_generated_video_download-test_{index}",
                "icon": ":material/download:",
                "on_click": "ignore",
                "use_container_width": True,
            },
        )
        for index in range(video_count)
    ]
    assert open_task_folder.call_count == expected_open_count

    # A lazy download still validates its original owner at the time of read.
    sibling = tmp_path / "other-task" / video_paths[0].name
    sibling.parent.mkdir()
    sibling.write_bytes(b"other task result")
    realpath = os.path.realpath
    monkeypatch.setattr(
        os.path,
        "realpath",
        lambda path, *args, **kwargs: (
            str(sibling) if os.fspath(path) == str(video_paths[0])
            else realpath(path, *args, **kwargs)
        ),
    )
    with pytest.raises(FileNotFoundError, match="task video is unavailable"):
        fake_st.downloads[0][1]()
    if expected_open_count:
        open_task_folder.assert_called_once_with("download-test")


def test_submit_generation_returns_while_pipeline_is_still_running():
    """后台流水线未结束时，提交函数必须已经返回，让 Streamlit 完成本次渲染。"""
    task_id = "background-submit-test"
    started = threading.Event()
    release = threading.Event()
    finished = threading.Event()

    def blocking_start(**_kwargs):
        started.set()
        release.wait(timeout=5)
        finished.set()
        return {"videos": ["/tmp/final-1.mp4"]}

    params = VideoParams(video_subject="异步生成测试")
    try:
        with (
            patch.object(webui_task.tm, "start", side_effect=blocking_start),
            patch.object(
                webui_task.config,
                "runtime_config_lock",
                return_value=nullcontext(),
            ),
        ):
            started_at = time.monotonic()
            webui_task.submit_generation(task_id, params, capture_logs=False)
            elapsed = time.monotonic() - started_at

            assert started.wait(timeout=2)
            assert elapsed < 0.5
            assert not finished.is_set()
            task = webui_task.sm.state.get_task(task_id)
            assert task["state"] == const.TASK_STATE_PROCESSING
    finally:
        release.set()
        assert finished.wait(timeout=2)
        webui_task.sm.state.delete_task(task_id)


def test_submit_generation_copies_params_before_starting_worker():
    """页面后续 rerun 或流水线内部修改参数时，不能反向污染当前表单对象。"""
    params = VideoParams(video_subject="参数隔离测试")
    with patch.object(webui_task._task_manager, "add_task") as add_task:
        webui_task.submit_generation("copied-params-test", params, capture_logs=False)

    submitted_params = add_task.call_args.kwargs["params"]
    assert submitted_params == params
    assert submitted_params is not params
    webui_task.sm.state.delete_task("copied-params-test")


def test_submit_generation_keeps_voxcpm_reference_audio_out_of_params():
    """参考音频仅属于内存中的当前请求，不能进入可持久化任务参数。"""
    params = VideoParams(video_subject="task isolation")
    reference_audio = b"bounded-reference-wav"
    prompt_audio = b"bounded-prompt-wav"
    prompt_text = "delivery transcript"
    with patch.object(webui_task._task_manager, "add_task") as add_task:
        webui_task.submit_generation(
            "reference-audio-isolation",
            params,
            capture_logs=False,
            voxcpm_reference_audio=reference_audio,
            voxcpm_prompt_audio=prompt_audio,
            voxcpm_prompt_text=prompt_text,
        )

    submitted_params = add_task.call_args.kwargs["params"]
    serialized_params = submitted_params.model_dump_json()
    assert "voxcpm_reference_audio" not in serialized_params
    assert "voxcpm_prompt_audio" not in serialized_params
    assert "voxcpm_prompt_text" not in serialized_params
    assert reference_audio.decode("ascii") not in serialized_params
    assert prompt_audio.decode("ascii") not in serialized_params
    assert prompt_text not in serialized_params
    assert add_task.call_args.kwargs["voxcpm_reference_audio"] == reference_audio
    assert add_task.call_args.kwargs["voxcpm_prompt_audio"] == prompt_audio
    assert add_task.call_args.kwargs["voxcpm_prompt_text"] == prompt_text
    webui_task.sm.state.delete_task("reference-audio-isolation")


def test_scheduling_failure_is_saved_as_terminal_task_state():
    """队列或线程启动失败时不能让任务管理器永久停留在“生成中”。"""
    task_id = "scheduling-failure-test"
    params = VideoParams(video_subject="调度失败测试")
    with patch.object(
        webui_task._task_manager,
        "add_task",
        side_effect=RuntimeError("worker unavailable"),
    ):
        with pytest.raises(RuntimeError, match="worker unavailable"):
            webui_task.submit_generation(task_id, params, capture_logs=False)

    task = webui_task.sm.state.get_task(task_id)
    assert task["state"] == const.TASK_STATE_FAILED
    assert task["failed_stage"] == "scheduling"
    assert task["error"] == "RuntimeError: worker unavailable"
    webui_task.sm.state.delete_task(task_id)


def test_worker_logs_are_available_without_streamlit_session_state():
    """后台日志写入线程安全缓存，页面只需轮询快照即可恢复实时日志。"""
    task_id = "captured-log-test"
    with webui_task._task_logs_lock:
        webui_task._task_logs.pop(task_id, None)

    def logged_start(**_kwargs):
        logger.info("unique background task log")
        return {"videos": ["/tmp/final-1.mp4"]}

    with (
        patch.object(webui_task.tm, "start", side_effect=logged_start),
        patch.object(
            webui_task.config,
            "runtime_config_lock",
            return_value=nullcontext(),
        ),
    ):
        result = webui_task._run_generation(
            task_id,
            VideoParams(video_subject="日志测试"),
            capture_logs=True,
        )

    assert result == {"videos": ["/tmp/final-1.mp4"]}
    records = webui_task.get_task_logs(task_id)
    assert len(records) == 1
    assert re.fullmatch(
        r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} \| INFO \| "
        r'"\./test/services/test_webui_task\.py:\d+": logged_start '
        r"- unique background task log",
        records[0],
    )


def test_bound_helper_thread_logs_reach_the_task_log():
    """
    并行下载、片段编码和 ffmpeg 心跳都在任务启动的辅助线程里写日志。只按工作
    线程 ID 过滤时这些记录会被丢弃，WebUI 在耗时最长的阶段反而没有任何输出。
    经 bind_log_scope 绑定的辅助线程必须计入所属任务，未绑定的线程仍然排除，
    否则同时运行的 API 任务日志会混进来。
    """
    task_id = "helper-thread-log-test"
    with webui_task._task_logs_lock:
        webui_task._task_logs.pop(task_id, None)

    def logged_start(**_kwargs):
        bound = threading.Thread(
            target=logging_utils.bind_log_scope(
                lambda: logger.info("bound helper thread log")
            )
        )
        unrelated = threading.Thread(
            target=lambda: logger.info("unrelated thread log")
        )
        for thread in (bound, unrelated):
            thread.start()
        for thread in (bound, unrelated):
            thread.join()
        return {"videos": []}

    with (
        patch.object(webui_task.tm, "start", side_effect=logged_start),
        patch.object(
            webui_task.config,
            "runtime_config_lock",
            return_value=nullcontext(),
        ),
    ):
        webui_task._run_generation(
            task_id,
            VideoParams(video_subject="辅助线程日志"),
            capture_logs=True,
        )

    messages = "\n".join(webui_task.get_task_logs(task_id))
    assert "bound helper thread log" in messages
    assert "unrelated thread log" not in messages


def test_bind_log_scope_follows_nested_helpers_and_is_released():
    """
    辅助线程再启动的线程（例如并行片段里的心跳）也要归属最初的任务线程。
    线程结束后必须解除绑定：线程 ID 会被系统复用，残留的映射会把之后无关
    线程的日志错误地算进旧任务。
    """
    root_thread_id = threading.get_ident()
    seen = {}

    def inner():
        seen["inner_scope"] = logging_utils.log_scope_thread_id()

    def outer():
        seen["outer_thread_id"] = threading.get_ident()
        seen["outer_scope"] = logging_utils.log_scope_thread_id()
        nested = threading.Thread(target=logging_utils.bind_log_scope(inner))
        nested.start()
        nested.join()

    helper = threading.Thread(target=logging_utils.bind_log_scope(outer))
    helper.start()
    helper.join()

    assert seen["outer_scope"] == root_thread_id
    assert seen["inner_scope"] == root_thread_id
    assert (
        logging_utils.log_scope_thread_id(seen["outer_thread_id"])
        == seen["outer_thread_id"]
    )
    assert logging_utils.log_scope_thread_id() == root_thread_id


def test_bind_log_scope_runs_inline_calls_without_rebinding():
    """同一线程内直接调用包装后的函数时保持原样返回值，不改动作用域。"""
    bound = logging_utils.bind_log_scope(lambda value: value * 2)

    assert bound(21) == 42
    assert logging_utils.log_scope_thread_id() == threading.get_ident()


def test_webui_worker_forwards_reference_audio_to_pipeline():
    reference_audio = b"task-local-reference-wav"
    prompt_audio = b"task-local-prompt-wav"
    prompt_text = "task-local transcript"
    with (
        patch.object(webui_task.tm, "start", return_value={"videos": []}) as start,
        patch.object(
            webui_task.config,
            "runtime_config_lock",
            return_value=nullcontext(),
        ),
    ):
        webui_task._run_generation(
            "reference-audio-forwarding",
            VideoParams(video_subject="reference forwarding"),
            capture_logs=False,
            voxcpm_reference_audio=reference_audio,
            voxcpm_prompt_audio=prompt_audio,
            voxcpm_prompt_text=prompt_text,
        )

    assert start.call_args.kwargs["voxcpm_reference_audio"] == reference_audio
    assert start.call_args.kwargs["voxcpm_prompt_audio"] == prompt_audio
    assert start.call_args.kwargs["voxcpm_prompt_text"] == prompt_text


def test_log_paths_stay_posix_style_on_every_platform():
    """
    调用位置必须始终显示为 ``./app/services/task.py``。

    Windows 的 ``os.path.relpath`` 返回反斜杠分隔的路径，直接拼接会输出
    ``./app\\services\\task.py``，同一份日志在不同系统上格式不一致，也无法
    和上面按正斜杠断言的后台日志回归测试对齐。
    """
    record = _log_record(
        os.path.join(logging_utils.PROJECT_ROOT, "app", "services", "task.py")
    )

    logging_utils.format_log_record(record)

    assert record["file"].path == "./app/services/task.py"


def test_log_messages_shorten_only_the_complete_project_root():
    """
    同级目录（如 ``<root>-backup``、``<root>2``）只是与项目根路径前缀相同，
    不能被改写成 ``.-backup`` 这类错误路径；项目内路径仍应缩短。
    """
    root = logging_utils.PROJECT_ROOT
    record = _log_record(
        os.path.join(root, "app", "services", "task.py"),
        message=(
            f"saved {root}{os.sep}storage{os.sep}a.mp4, "
            f"backup {root}-backup{os.sep}final.mp4, copy {root}2{os.sep}b.mp4, "
            f"root {root}"
        ),
    )

    logging_utils.format_log_record(record)

    assert record["message"] == (
        f"saved .{os.sep}storage{os.sep}a.mp4, "
        f"backup {root}-backup{os.sep}final.mp4, copy {root}2{os.sep}b.mp4, "
        "root ."
    )


def test_log_paths_on_another_mount_do_not_discard_the_record():
    """
    映射盘或 ``subst`` 盘启动时不能让整条日志消失。

    这种部署下调用栈里的路径仍在 ``X:``，而 ``PROJECT_ROOT`` 已被 realpath
    解析回 ``C:``，``os.path.relpath`` 会抛出 ``ValueError``。loguru 捕获
    格式化异常后会丢弃记录，终端和 WebUI 日志面板会同时变空。
    """
    absolute_path = os.path.join(
        logging_utils.PROJECT_ROOT, "app", "services", "task.py"
    )
    record = _log_record(absolute_path)

    with patch.object(
        logging_utils.os.path,
        "relpath",
        side_effect=ValueError("path is on mount 'X:', start on mount 'C:'"),
    ):
        log_format = logging_utils.format_log_record(record)

    assert log_format == logging_utils.LOG_RECORD_FORMAT
    assert record["file"].path == absolute_path


def test_log_paths_outside_the_project_keep_the_absolute_path():
    """项目目录之外的文件保持绝对路径，避免输出 ``./../..`` 这类回溯路径。"""
    outside_path = os.path.join(
        os.path.dirname(logging_utils.PROJECT_ROOT), "site-packages", "worker.py"
    )
    record = _log_record(outside_path)

    logging_utils.format_log_record(record)

    assert record["file"].path == outside_path


def test_generation_log_fragment_refreshes_within_half_a_second():
    """日志轮询间隔不能退回到明显落后于终端输出的秒级刷新。"""
    assert webui_task.TASK_LOG_REFRESH_INTERVAL_SECONDS <= 0.5

    tree = ast.parse(Path(run_view.__file__).read_text(encoding="utf-8"))
    function = next(
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef)
        and node.name == "render_running_generation_task"
    )
    decorator = function.decorator_list[0]
    assert isinstance(decorator, ast.Call)
    assert _attribute_name(decorator.func) == "st.fragment"
    run_every = next(
        keyword.value for keyword in decorator.keywords if keyword.arg == "run_every"
    )
    assert ast.unparse(run_every) == ("webui_task.TASK_LOG_REFRESH_INTERVAL_SECONDS")


def test_generation_submit_skips_duplicate_config_save():
    """
    提交任务后不能在页面末尾再次等待配置锁。

    后台任务会在完整生成期间持有 runtime_config_lock。生成分支已经请求过
    非阻塞保存，页面末尾无需重复请求；普通交互则继续通过同一个非阻塞 helper
    保存，不能重新退回 config.save_config。
    """
    tree = ast.parse(WEBUI_MAIN.read_text(encoding="utf-8"))
    controls_tree = ast.parse(Path(controls.__file__).read_text(encoding="utf-8"))
    controls_function = next(
        node
        for node in controls_tree.body
        if isinstance(node, ast.FunctionDef)
        and node.name == "render_generation_controls"
    )
    application = next(
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "_render_application"
    )

    assert isinstance(controls_function.body[-1], ast.Return)
    assert ast.unparse(controls_function.body[-1].value) == "start_button"

    submitted_assignment = next(
        node
        for node in application.body
        if isinstance(node, ast.Assign)
        and any(
            isinstance(target, ast.Name) and target.id == "generation_submitted"
            for target in node.targets
        )
    )
    assert isinstance(submitted_assignment.value, ast.Call)
    assert _attribute_name(submitted_assignment.value.func) == (
        "render_generation_controls"
    )

    guarded_save = next(
        node
        for node in application.body
        if isinstance(node, ast.If)
        and ast.unparse(node.test) == "not generation_submitted"
    )
    guarded_calls = {
        _attribute_name(node.func)
        for node in ast.walk(guarded_save)
        if isinstance(node, ast.Call)
    }
    assert guarded_calls == {"_save_runtime_config"}


def test_terminal_logger_reload_preserves_task_log_handler():
    """热重载只能替换终端 handler，不能清空后台任务的日志 sink。"""
    previous_handler_id = logging_utils._terminal_handler_id
    try:
        with (
            patch.object(logging_utils.logger, "remove") as remove,
            patch.object(logging_utils.logger, "add", return_value=456) as add,
        ):
            logging_utils._terminal_handler_id = 123
            handler_id = logging_utils.configure_terminal_logger(
                sink=object(),
                level="DEBUG",
                colorize=True,
            )

        assert handler_id == 456
        remove.assert_called_once_with(123)
        add.assert_called_once()
        assert logging_utils._terminal_handler_id == 456
    finally:
        logging_utils._terminal_handler_id = previous_handler_id


def test_worker_wrapper_failure_is_saved_instead_of_leaving_processing_state():
    """日志或配置包装层异常也必须转换成可查询的失败终态。"""
    task_id = "worker-wrapper-failure-test"
    with (
        patch.object(webui_task.tm, "start", side_effect=RuntimeError("lock failed")),
        patch.object(
            webui_task.config,
            "runtime_config_lock",
            return_value=nullcontext(),
        ),
    ):
        result = webui_task._run_generation(
            task_id,
            VideoParams(video_subject="工作线程失败测试"),
            capture_logs=False,
        )

    assert result["state"] == const.TASK_STATE_FAILED
    assert result["failed_stage"] == "webui_worker"
    task = webui_task.sm.state.get_task(task_id)
    assert task["state"] == const.TASK_STATE_FAILED
    assert task["error"] == "RuntimeError: lock failed"
    webui_task.sm.state.delete_task(task_id)



def test_uncapped_task_summary_includes_older_runtime_and_history_records(monkeypatch):
    records = [
        {"task_id": f"runtime-{i}", "state": const.TASK_STATE_COMPLETE}
        for i in range(55)
    ]
    records[-1]["state"] = const.TASK_STATE_PROCESSING
    state = SimpleNamespace(
        get_all_tasks=lambda page, size: (records[:size], len(records)),
        list_task_ids=lambda: [item["task_id"] for item in records],
        get_task=lambda task_id: next(item for item in records if item["task_id"] == task_id),
    )
    scan_history = MagicMock(side_effect=AssertionError("cached history must be reused"))
    namespace = {
        "_scan_history_tasks": scan_history,
        "_active_generation_tasks": lambda: {},
        "sm": SimpleNamespace(state=state),
        "utils": SimpleNamespace(task_dir=lambda: "/tasks"),
        "os": os,
        "logger": MagicMock(),
    }
    for key, value in namespace.items():
        monkeypatch.setattr(task_history, key, value)
    history = [{"task_id": f"history-{i}", "mtime": i} for i in range(65)]
    tasks = task_history._collect_task_summaries(limit=None, history_snapshot=history)
    assert len(tasks) == 120
    assert next(item for item in tasks if item["task_id"] == "runtime-54")["state"] == const.TASK_STATE_PROCESSING
    closed = task_history._collect_task_summaries(limit=None, include_history=False)
    assert len(closed) == 55
    scan_history.assert_not_called()


@pytest.mark.parametrize("section", ["kokoro", "minimax_tts", "fish_audio", "voxcpm", "aniwaffle"])
def test_submission_signature_includes_registered_tts_sections(section):
    settings = getattr(webui_task.config, section)
    params = VideoParams(video_subject="fixture")
    with patch.dict(settings, {"api_key": "fixture-a"}):
        before = webui_task._submission_signature(params, (), None, None, None)
    with patch.dict(settings, {"api_key": "fixture-b"}):
        after = webui_task._submission_signature(params, (), None, None, None)
    assert before != after


def test_worker_rejects_stale_infistar_billing_confirmation():
    params = VideoParams(video_subject="fixture", video_source="infistar")
    with (
        patch.object(webui_task.config, "runtime_config_lock", return_value=nullcontext()),
        patch.object(webui_task.infistar_video, "charge_signature", return_value="new-signature"),
        patch.object(webui_task.tm, "start") as start,
        patch.object(webui_task.tm, "_mark_task_failed", return_value={"failed_stage": "preflight"}) as fail,
    ):
        result = webui_task._run_generation(
            "fixture", params, capture_logs=False,
            infistar_charge_signature="confirmed-signature",
        )
    start.assert_not_called()
    assert result["failed_stage"] == "preflight"
    assert "confirm" in fail.call_args.args[2]


@pytest.mark.parametrize(("source", "settings", "changed_settings"), [
    ("wavespeed", {"wavespeed_api_keys": ["test-only"]}, {}),
    ("wavespeed", {"wavespeed_api_keys": ["test-only"]},
     {"wavespeed_text_to_video_model": "changed/model"}),
    ("useapi_image", {"useapi_api_token": "test-only", "useapi_image_model": "nano-banana-2-lite"},
     {"useapi_image_model": "kling-kolors-v3-0"}),
    ("loopling", {"loopling_api_key": "test-only"}, {"loopling_video_model": "seedance-2.6"}),
    ("flatkey", {"flatkey_video_api_key": "test-only"}, {"flatkey_video_model": "seedance-2.5"}),
])
def test_queued_material_confirmation_applies_to_the_same_model(source, settings, changed_settings):
    params = VideoParams(video_subject="fixture", video_source=source)
    signature = webui_task.material_billing.charge_signature(source, settings)
    with (
        patch.object(webui_task.config, "app", settings | changed_settings),
        patch.object(webui_task.config, "runtime_config_lock", return_value=nullcontext()),
        patch.object(webui_task.tm, "start", return_value={"started": True}) as start,
        patch.object(webui_task.tm, "_mark_task_failed", return_value={"failed_stage": "preflight"}) as fail,
    ):
        result = webui_task._run_generation(
            "fixture", params, capture_logs=False, material_charge_signature=signature,
        )
    if changed_settings:
        start.assert_not_called()
        assert result == {"failed_stage": "preflight"}
        assert "settings changed" in fail.call_args.args[2]
    else:
        fail.assert_not_called()
        assert result == {"started": True}
        start.assert_called_once()


@pytest.mark.parametrize("bgm_type,changed_settings,starts", [
    ("useapi", {}, True),
    ("useapi", {"useapi_music_model": "mureka:V9.5"}, False),
    ("useapi", {"useapi_api_token": "tok-B"}, False),
    # Without useapi.net music, its model does not matter to the narration.
    ("", {"useapi_music_model": "mureka:V9.5"}, True),
    ("", {"useapi_api_token": "tok-B"}, False),
])
def test_queued_useapi_audio_keeps_the_confirmed_account_and_model(
    bgm_type, changed_settings, starts
):
    settings = {"useapi_api_token": "tok-A", "useapi_music_model": "flowmusic:lyria-3.5"}
    params = VideoParams(
        video_subject="fixture", video_source="local", voice_name="useapi-vids:Holt",
        bgm_type=bgm_type, bgm_volume=0.2,
    )
    signature = webui_task.useapi_audio_billing.charge_signature(params, settings)
    with (
        patch.object(webui_task.config, "app", settings | changed_settings),
        patch.object(webui_task.config, "runtime_config_lock", return_value=nullcontext()),
        patch.object(webui_task.tm, "start", return_value={"started": True}) as start,
        patch.object(webui_task.tm, "_mark_task_failed", return_value={"failed_stage": "preflight"}) as fail,
    ):
        result = webui_task._run_generation(
            "fixture", params, capture_logs=False, useapi_audio_charge_signature=signature,
        )
    if starts:
        fail.assert_not_called()
        assert result == {"started": True}
    else:
        start.assert_not_called()
        assert result == {"failed_stage": "preflight"}
        assert "settings changed" in fail.call_args.args[2]


def test_submission_hands_the_useapi_audio_confirmation_to_the_worker():
    params = VideoParams(video_subject="fixture", video_source="local")
    with (
        patch.object(webui_task._task_manager, "add_task") as add_task,
        patch.object(webui_task.sm.state, "update_task"),
        patch.dict(webui_task._active_submissions, {}, clear=True),
    ):
        webui_task.submit_generation(
            "fixture", params, useapi_audio_charge_signature="confirmed",
        )
    assert add_task.call_args.kwargs["useapi_audio_charge_signature"] == "confirmed"


@pytest.mark.parametrize("entry,payload_key", [
    ("apply_pending_task_restore", "task_restore_payload"),
    ("apply_pending_settings_preset", "settings_preset_payload"),
])
@pytest.mark.parametrize("params,error_key", [
    ({"video_source": "removed-provider"}, "Restore Material Provider Unavailable"),
    ({"video_source": ["pexels"]}, "Restore Material Provider Unavailable"),
    ({"voice_name": "removed-provider:opaque"}, "Restore TTS Provider Unavailable"),
])
def test_restore_entry_rejects_unknown_provider_before_mutating_settings(
    entry, payload_key, params, error_key, monkeypatch
):
    existing = {
        "video_subject": "current subject",
        "tts_voice_by_provider": {"kokoro": "kokoro:af_heart"},
        "video_source_select": "pexels",
    }
    payload = {"task_id": "historic", "params": params} if entry == "apply_pending_task_restore" else params
    st = SimpleNamespace(session_state={**existing, payload_key: payload}, error=MagicMock())
    logger_mock = MagicMock()
    monkeypatch.setattr(restore_state, "st", st)
    monkeypatch.setattr(restore_state, "logger", logger_mock)
    apply = getattr(restore_state, entry)

    assert apply(tr=lambda value: value) is False
    assert st.session_state == existing
    st.error.assert_called_once_with(error_key)
    logger_mock.info.assert_not_called()
    assert apply(tr=lambda value: value) is False
    st.error.assert_called_once()
