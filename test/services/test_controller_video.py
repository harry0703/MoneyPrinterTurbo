import asyncio
import errno
import os
import shutil
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import redis
from fastapi.testclient import TestClient
from PIL import Image

from app import asgi
from app.config import config
from app.controllers.manager.base_manager import TaskQueueFullError
from app.controllers.manager.redis_manager import RedisTaskManager
from app.controllers.v1 import video as video_controller
from app.models import const
from app.models.exception import HttpException
from app.models.schema import (
    MaterialInfo,
    TaskDeletionResponse,
    TaskListResponse,
    TaskQueryResponse,
    TaskVideoRequest,
    VideoParams,
)
from app.services import material_upload
from app.services import state as sm
from app.utils import utils


class TestVideoControllerHelpers(unittest.TestCase):
    @staticmethod
    def _request(range_header=None):
        headers = {"x-task-id": "request-123"}
        if range_header is not None:
            headers["Range"] = range_header
        return SimpleNamespace(headers=headers, method="GET")

    def test_sanitize_upload_filename_removes_client_path(self):
        """Windows 和 POSIX 客户端路径都只能保留最后一段安全文件名。"""
        for filename, expected in (
            (r"C:\videos\clip.MOV", "clip.MOV"),
            ("../../images/photo.png", "photo.png"),
        ):
            with self.subTest(filename=filename):
                self.assertEqual(
                    video_controller._sanitize_upload_filename(filename, "request-123"),
                    expected,
                )

    def test_local_material_list_skips_broken_and_external_symlinks(self):
        """One stale link must not 500 the picker or reveal external file metadata."""
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            material_dir = root / "materials"
            material_dir.mkdir()
            (material_dir / "clip.mp4").write_bytes(b"video")
            external = root / "private.mp4"
            external.write_bytes(b"private contents")
            try:
                (material_dir / "external.mp4").symlink_to(external)
                (material_dir / "broken.mp4").symlink_to(root / "missing.mp4")
            except (OSError, NotImplementedError) as exc:
                self.skipTest(f"symlinks are unavailable: {exc}")

            with patch.object(
                video_controller.utils, "storage_dir", return_value=str(material_dir)
            ):
                response = video_controller.get_video_materials_list(self._request())

        self.assertEqual(response["data"]["files"], [
            {"name": "clip.mp4", "size": 5, "file": "clip.mp4"}
        ])

    def test_local_material_list_includes_supported_uppercase_extensions(self):
        """Manually copied materials should be listed like uploads on any OS."""
        with tempfile.TemporaryDirectory() as temp_dir:
            (Path(temp_dir) / "photo.PNG").write_bytes(b"image")
            with patch.object(
                video_controller.utils, "storage_dir", return_value=temp_dir
            ):
                response = video_controller.get_video_materials_list(self._request())

        self.assertEqual(response["data"]["files"], [
            {"name": "photo.PNG", "size": 5, "file": "photo.PNG"}
        ])

    def test_local_material_list_keeps_only_the_uploaded_photo_after_processing(self):
        photo = BytesIO()
        exif = Image.Exif()
        exif[274] = 6  # A phone photo that needs an upright copy before rendering.
        Image.new("RGB", (640, 480), "blue").save(photo, "JPEG", exif=exif)
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.dict(config.app, {"api_key": ""}),
            patch.object(utils, "storage_dir", return_value=directory),
        ):
            client = TestClient(asgi.app)
            endpoint = "/api/v1/video_materials"
            upload = client.post(
                endpoint, files={"file": ("photo.jpg", photo.getvalue(), "image/jpeg")}
            )
            self.assertEqual(upload.status_code, 200)
            source = upload.json()["data"]["file"]
            params = VideoParams(
                video_subject="photo",
                video_source="local",
                video_clip_duration=1,
                video_materials=[MaterialInfo(provider="local", url=source)],
            )
            (clip,) = video_controller.tm.get_video_materials("photo", params, [], 1)
            response = client.get(endpoint)

            self.assertEqual(response.status_code, 200)
            self.assertEqual(
                [item["file"] for item in response.json()["data"]["files"]], [source]
            )
            self.assertTrue(Path(clip).is_file())
            self.assertTrue(list(Path(directory).glob("*.sanitized.png")))

    def test_local_material_list_distinguishes_render_names_from_user_files(self):
        digest, duration = "a" * 64, "b" * 16
        rendered = [
            f"{digest}.zoom-{duration}.mp4",  # Before smooth zoom.
            f"{digest}.zoom-smooth-1080x1920-{duration}.mp4",
            f"{digest}.static-1080x810-{duration}.mp4",
            f"{digest}.static-{duration}.mp4",
        ]
        originals = [
            "photo.sanitized.png",
            f"{digest}.png",
            f"{digest}.mp4",
            f"scene.zoom-smooth-{duration}.mp4",
            f"{digest}.static-take.mp4",
            f"{digest}.static-preview-{duration}.mp4",
            f"{digest}.pan-{duration}.mp4",
            f"{digest}.zoom-1080x1920-{duration}.mp4",
        ]
        with tempfile.TemporaryDirectory() as directory:
            for name in rendered + originals:
                (Path(directory) / name).write_bytes(b"media")
            with patch.object(utils, "storage_dir", return_value=directory):
                response = video_controller.get_video_materials_list(self._request())
            self.assertEqual(
                [item["file"] for item in response["data"]["files"]], sorted(originals)
            )

    def test_fastapi_startup_recovers_interrupted_cross_posts(self):
        """API 进程启动时必须执行一次发布遗留状态恢复。"""
        from app.services import task as task_service

        with patch.object(task_service, "recover_interrupted_cross_posts") as recover:

            async def run_lifespan():
                async with asgi.application_lifespan(asgi.app):
                    recover.assert_called_once_with()

            asyncio.run(run_lifespan())

    def test_fastapi_startup_resumes_persisted_redis_queue(self):
        """A restart must dispatch queued Redis work before serving requests."""
        from app.services import task as task_service

        with patch("app.controllers.manager.redis_manager.redis.Redis.from_url"):
            manager = RedisTaskManager(2, "redis://localhost:6379/0")

        with (
            patch.object(video_controller, "task_manager", manager),
            patch.object(manager, "check_queue") as check_queue,
            patch.object(manager, "start_queue_dispatcher") as start_dispatcher,
            patch.object(manager, "stop_queue_dispatcher") as stop_dispatcher,
            patch.object(task_service, "recover_interrupted_cross_posts"),
        ):
            async def run_lifespan():
                async with asgi.application_lifespan(asgi.app):
                    self.assertEqual(check_queue.call_count, 2)

            asyncio.run(run_lifespan())

        start_dispatcher.assert_called_once_with()
        stop_dispatcher.assert_called_once_with()

    def test_sanitize_upload_filename_rejects_empty_name(self):
        """空文件名和目录占位符不能进入服务端存储路径。"""
        for filename in ("", ".", "..", "/"):
            with self.subTest(filename=filename):
                with self.assertRaises(HttpException) as raised:
                    video_controller._sanitize_upload_filename(filename, "request-123")
                self.assertEqual(raised.exception.status_code, 400)

    def test_resolve_path_maps_missing_and_unsafe_files(self):
        """不存在文件返回 404，目录穿越等非法路径返回 403。"""
        for error, expected_status in (
            ("file does not exist", 404),
            ("path escapes base directory", 403),
        ):
            with self.subTest(error=error):
                with patch.object(
                    video_controller.file_security,
                    "resolve_path_within_directory",
                    side_effect=ValueError(error),
                ):
                    with self.assertRaises(HttpException) as raised:
                        video_controller._resolve_path_within_directory(
                            "/tasks", "../secret", "request-123"
                        )
                self.assertEqual(raised.exception.status_code, expected_status)

    def test_parse_byte_range_supports_common_player_requests(self):
        """播放器常见的闭区间、开放区间和后缀区间都应得到准确边界。"""
        cases = (
            (None, (0, 9)),
            ("bytes=2-5", (2, 5)),
            ("bytes=4-", (4, 9)),
            ("bytes=-4", (6, 9)),
            ("bytes=2-50", (2, 9)),
        )
        for header, expected in cases:
            with self.subTest(header=header):
                self.assertEqual(
                    video_controller._parse_byte_range(header, 10, "request-123"),
                    expected,
                )

    def test_parse_byte_range_rejects_malformed_or_out_of_bounds_requests(self):
        """非法 Range 必须返回 416，不能因 split 或 int 转换异常变成 500。"""
        invalid_headers = (
            "items=0-1",
            "bytes=",
            "bytes=10-",
            "bytes=5-2",
            "bytes=0-1,3-4",
        )
        for header in invalid_headers:
            with self.subTest(header=header):
                with self.assertRaises(HttpException) as raised:
                    video_controller._parse_byte_range(header, 10, "request-123")
                self.assertEqual(raised.exception.status_code, 416)


class TestVideoControllerTasks(unittest.TestCase):
    @staticmethod
    def _request():
        return SimpleNamespace(headers={"x-task-id": "request-123"}, method="GET")

    def test_video_task_rejects_font_outside_font_directory_before_queueing(self):
        """非法字体路径必须在任务入队前返回 403，不产生付费后台任务。"""
        with tempfile.TemporaryDirectory() as temp_dir:
            font_dir = Path(temp_dir, "fonts")
            font_dir.mkdir()
            outside = Path(temp_dir, "outside.ttf")
            outside.write_bytes(b"not a font")

            for font_name in (str(outside), "../outside.ttf"):
                with (
                    self.subTest(font_name=font_name),
                    patch.object(video_controller.utils, "font_dir", return_value=str(font_dir)),
                    patch.object(video_controller.sm.state, "update_task") as update_task,
                    patch.object(video_controller.task_manager, "add_task") as add_task,
                ):
                    body = TaskVideoRequest(video_subject="Coffee", font_name=font_name)
                    with self.assertRaises(HttpException) as raised:
                        video_controller.create_task(self._request(), body, stop_at="video")

                    self.assertEqual(raised.exception.status_code, 403)
                    update_task.assert_not_called()
                    add_task.assert_not_called()

    def test_video_task_rejects_font_symlink_outside_font_directory(self):
        """即使路径字符串位于字体目录内，也不能借符号链接读取目录外文件。"""
        with tempfile.TemporaryDirectory() as temp_dir:
            font_dir = Path(temp_dir, "fonts")
            font_dir.mkdir()
            outside = Path(temp_dir, "outside.ttf")
            outside.write_bytes(b"not a font")
            try:
                (font_dir / "linked.ttf").symlink_to(outside)
            except (NotImplementedError, OSError) as exc:
                self.skipTest(f"symlinks are unavailable: {exc}")

            with (
                patch.object(video_controller.utils, "font_dir", return_value=str(font_dir)),
                patch.object(video_controller.sm.state, "update_task") as update_task,
                patch.object(video_controller.task_manager, "add_task") as add_task,
            ):
                body = TaskVideoRequest(video_subject="Coffee", font_name="linked.ttf")
                with self.assertRaises(HttpException) as raised:
                    video_controller.create_task(self._request(), body, stop_at="video")

            self.assertEqual(raised.exception.status_code, 403)
            update_task.assert_not_called()
            add_task.assert_not_called()

    def test_video_task_accepts_font_inside_directory_and_ignores_disabled_subtitles(self):
        """正常字体仍能入队，关闭字幕时保留原有的未使用字体兼容行为。"""
        with tempfile.TemporaryDirectory() as temp_dir:
            font_dir = Path(temp_dir, "fonts")
            font_dir.mkdir()
            (font_dir / "custom.ttf").write_bytes(b"font file")
            cases = (
                TaskVideoRequest(video_subject="Coffee", font_name="custom.ttf"),
                TaskVideoRequest(
                    video_subject="Coffee", subtitle_enabled=False, font_name="../unused.ttf"
                ),
            )
            for body in cases:
                with (
                    self.subTest(font_name=body.font_name, enabled=body.subtitle_enabled),
                    patch.object(video_controller.utils, "font_dir", return_value=str(font_dir)),
                    patch.object(video_controller.sm.state, "update_task") as update_task,
                    patch.object(video_controller.task_manager, "add_task") as add_task,
                ):
                    response = video_controller.create_task(
                        self._request(), body, stop_at="video"
                    )

                self.assertEqual(response["status"], 200)
                update_task.assert_called_once()
                add_task.assert_called_once()

    def test_create_task_queues_requested_pipeline_stage(self):
        """创建任务应持久化初始状态，并把原请求模型与停止阶段交给队列。"""
        body = MagicMock()
        body.model_dump.return_value = {"video_subject": "Coffee"}

        with (
            patch.object(video_controller.utils, "get_uuid", return_value="task-123"),
            patch.object(video_controller.sm.state, "update_task") as update_task,
            patch.object(video_controller.task_manager, "add_task") as add_task,
        ):
            response = video_controller.create_task(
                self._request(), body, stop_at="audio"
            )

        self.assertEqual(response["status"], 200)
        self.assertEqual(response["data"]["task_id"], "task-123")
        self.assertEqual(response["data"]["request_id"], "request-123")
        update_task.assert_called_once_with("task-123")
        add_task.assert_called_once_with(
            video_controller.tm.start,
            task_id="task-123",
            params=body,
            stop_at="audio",
        )

    def test_create_task_removes_state_when_queue_is_full(self):
        """队列已满时必须回滚刚创建的状态，并向调用方返回 429。"""
        body = MagicMock()
        body.model_dump.return_value = {"video_subject": "Coffee"}

        with (
            patch.object(video_controller.utils, "get_uuid", return_value="task-123"),
            patch.object(video_controller.sm.state, "update_task"),
            patch.object(
                video_controller.task_manager,
                "add_task",
                side_effect=TaskQueueFullError("queue full"),
            ),
            patch.object(video_controller.sm.state, "delete_task") as delete_task,
        ):
            with self.assertRaises(HttpException) as raised:
                video_controller.create_task(self._request(), body, stop_at="video")

        self.assertEqual(raised.exception.status_code, 429)
        delete_task.assert_called_once_with("task-123")

    def test_create_task_removes_state_when_scheduler_fails(self):
        """调度器未能接管任务时，不能留下永远处于 processing 的状态。"""
        body = MagicMock()
        body.model_dump.return_value = {"video_subject": "Coffee"}
        scheduling_error = RuntimeError("can't start new thread")
        state = sm.MemoryState()

        with (
            patch.object(video_controller.utils, "get_uuid", return_value="task-123"),
            patch.object(video_controller.sm, "state", state),
            patch.object(
                video_controller.task_manager,
                "add_task",
                side_effect=scheduling_error,
            ),
        ):
            with self.assertRaises(RuntimeError) as raised:
                video_controller.create_task(self._request(), body, stop_at="video")

        self.assertIs(raised.exception, scheduling_error)
        self.assertIsNone(state.get_task("task-123"))

    def test_get_all_tasks_preserves_pagination(self):
        """任务列表响应必须包含状态层返回的总数和请求分页参数。"""
        with patch.object(
            video_controller.sm.state,
            "get_all_tasks",
            return_value=([{"id": "task-1", "cross_post_owner": "internal"}], 21),
        ) as get_all:
            response = video_controller.get_all_tasks(
                self._request(), page=2, page_size=10
            )

        self.assertEqual(
            response["data"],
            {
                "tasks": [{"id": "task-1"}],
                "total": 21,
                "page": 2,
                "page_size": 10,
            },
        )
        get_all.assert_called_once_with(2, 10)

    def test_task_list_returns_download_urls_without_mutating_state(self):
        """List and detail endpoints must expose the same usable video URLs."""
        task_id = "listed-task-url"
        task_dir = utils.task_dir(task_id)
        video_path = os.path.join(task_dir, "final-1.mp4")
        audio_path = os.path.join(task_dir, "audio.mp3")
        subtitle_path = os.path.join(task_dir, "subtitle.srt")
        Path(video_path).write_bytes(b"fake-video")
        Path(audio_path).write_bytes(b"fake-audio")
        Path(subtitle_path).write_text("subtitle", encoding="utf-8")
        stored_task = {
            "task_id": task_id,
            "state": const.TASK_STATE_COMPLETE,
            "videos": [video_path],
            "combined_videos": [video_path],
            "audio_file": audio_path,
            "subtitle_path": subtitle_path,
        }

        try:
            with (
                patch.object(
                    video_controller.sm.state,
                    "get_all_tasks",
                    return_value=([stored_task], 1),
                ),
                patch.dict(config.app, {"endpoint": ""}),
            ):
                response = video_controller.get_all_tasks(
                    self._request(), page=1, page_size=10
                )

            listed = response["data"]["tasks"][0]
            expected_url = f"/tasks/{task_id}/final-1.mp4"
            self.assertEqual(listed["videos"], [expected_url])
            self.assertEqual(listed["combined_videos"], [expected_url])
            self.assertEqual(listed["audio_file"], f"/tasks/{task_id}/audio.mp3")
            self.assertEqual(listed["subtitle_path"], f"/tasks/{task_id}/subtitle.srt")
            self.assertEqual(stored_task["videos"], [video_path])
            self.assertEqual(stored_task["audio_file"], audio_path)
        finally:
            shutil.rmtree(task_dir, ignore_errors=True)

    def test_task_query_returns_relative_url_without_mutating_state(self):
        """
        endpoint 未配置时应返回相对任务 URL，且不能把展示用 URL 回写到状态，
        否则后续请求可能基于已改写数据重复拼接路径。
        """
        task_id = "controller-task-url"
        task_dir = utils.task_dir(task_id)
        video_path = os.path.join(task_dir, "final-1.mp4")
        audio_path = os.path.join(task_dir, "audio.mp3")
        subtitle_path = os.path.join(task_dir, "subtitle.srt")
        Path(video_path).write_bytes(b"fake-video")
        Path(audio_path).write_bytes(b"fake-audio")
        Path(subtitle_path).write_text("subtitle", encoding="utf-8")

        try:
            sm.state.update_task(
                task_id,
                state=const.TASK_STATE_COMPLETE,
                videos=[video_path],
                combined_videos=[video_path],
                audio_file=audio_path,
                subtitle_path=subtitle_path,
                cross_post_owner="localhost:123:internal",
            )
            with patch.dict(config.app, {"endpoint": ""}):
                response = video_controller.get_task(
                    self._request(), task_id=task_id, query=MagicMock()
                )

            self.assertEqual(
                response["data"]["videos"],
                [f"/tasks/{task_id}/final-1.mp4"],
            )
            self.assertEqual(response["data"]["audio_file"], f"/tasks/{task_id}/audio.mp3")
            self.assertEqual(response["data"]["subtitle_path"], f"/tasks/{task_id}/subtitle.srt")
            self.assertNotIn("cross_post_owner", response["data"])
            self.assertIn("cross_post_owner", sm.state.get_task(task_id))
            self.assertEqual(sm.state.get_task(task_id)["videos"], [video_path])
        finally:
            sm.state.delete_task(task_id)
            shutil.rmtree(task_dir, ignore_errors=True)

    def test_task_query_preserves_structured_failure_details(self):
        """失败阶段和错误信息必须通过任务查询接口原样返回。"""
        failed_task = {
            "task_id": "failed-task",
            "state": const.TASK_STATE_FAILED,
            "progress": 30,
            "failed_stage": "audio",
            "error": "TTS request timed out",
        }

        with patch.object(
            video_controller.sm.state,
            "get_task",
            return_value=failed_task,
        ):
            response = video_controller.get_task(
                self._request(), task_id="failed-task", query=MagicMock()
            )

        self.assertEqual(response["data"], failed_task)

    def test_task_query_schema_documents_success_and_failure_states(self):
        """OpenAPI 模型示例必须覆盖发布成功和生成失败两种状态。"""
        examples = TaskQueryResponse.model_json_schema()["examples"]

        self.assertEqual(examples[0]["data"]["cross_post_state"], "complete")
        self.assertEqual(examples[1]["data"]["failed_stage"], "audio")
        self.assertTrue(examples[1]["data"]["error"])

        task_data_schema = TaskQueryResponse.model_json_schema()["$defs"][
            "TaskStatusData"
        ]
        self.assertIn("failed_stage", task_data_schema["properties"])
        self.assertIn("cross_post_state", task_data_schema["properties"])

        list_schema = TaskListResponse.model_json_schema()
        self.assertIn("TaskListData", list_schema["$defs"])
        self.assertIn("TaskStatusData", list_schema["$defs"])

    def test_task_deletion_schema_defines_null_data_contract(self):
        """TaskDeletionResponse 的 OpenAPI 架构必须将 data 显式声明为 null 类型。"""
        schema = TaskDeletionResponse.model_json_schema()
        data_property = schema["properties"]["data"]

        self.assertEqual(data_property.get("type"), "null")
        self.assertIsNone(data_property.get("default"))

    def test_delete_rejects_generation_and_cross_posting_tasks(self):
        """生成中和发布中的任务都在读取目录，删除接口必须返回 409。"""
        busy_tasks = (
            {
                "task_id": "generating-task",
                "state": const.TASK_STATE_PROCESSING,
                "progress": 30,
            },
            {
                "task_id": "publishing-task",
                "state": const.TASK_STATE_COMPLETE,
                "progress": 100,
                "cross_post_state": const.CROSS_POST_STATE_PROCESSING,
            },
        )

        for task in busy_tasks:
            with (
                self.subTest(task_id=task["task_id"]),
                patch.object(
                    video_controller.sm.state,
                    "get_task",
                    return_value=task,
                ),
                patch.object(video_controller.sm.state, "delete_task") as delete_task,
            ):
                with self.assertRaises(HttpException) as raised:
                    video_controller.delete_video(
                        self._request(), task_id=task["task_id"]
                    )

                self.assertEqual(raised.exception.status_code, 409)
                delete_task.assert_not_called()

    def test_delete_allows_completed_task(self):
        """普通已完成任务仍应保持原有删除行为。"""
        completed_task = {
            "task_id": "completed-task",
            "state": const.TASK_STATE_COMPLETE,
            "progress": 100,
            "cross_post_state": const.CROSS_POST_STATE_COMPLETE,
        }

        with (
            patch.object(
                video_controller.sm.state,
                "get_task",
                return_value=completed_task,
            ),
            patch.object(
                video_controller.utils,
                "task_dir",
                return_value="/tmp/mpt-completed-task-test",
            ),
            patch.object(video_controller.os.path, "exists", return_value=False),
            patch.object(video_controller.sm.state, "delete_task") as delete_task,
        ):
            response = video_controller.delete_video(
                self._request(), task_id="completed-task"
            )

        self.assertEqual(response["status"], 200)
        delete_task.assert_called_once_with("completed-task")

    def test_delete_refuses_task_whose_directory_a_worker_still_holds(self):
        """A failed task whose worker process is only paused stays undeletable."""
        failed_task = {
            "task_id": "paused-worker-task",
            "state": const.TASK_STATE_FAILED,
            "progress": 30,
            "failed_stage": "worker",
        }

        with (
            patch.object(
                video_controller.sm.state, "get_task", return_value=failed_task
            ),
            patch.object(
                video_controller.tm, "is_task_directory_held", return_value=True
            ),
            patch.object(video_controller.shutil, "rmtree") as rmtree,
            patch.object(video_controller.sm.state, "delete_task") as delete_task,
        ):
            with self.assertRaises(HttpException) as raised:
                video_controller.delete_video(
                    self._request(), task_id="paused-worker-task"
                )

        self.assertEqual(raised.exception.status_code, 409)
        rmtree.assert_not_called()
        delete_task.assert_not_called()

    def test_delete_with_an_unusable_lock_depends_on_the_lock_file(self):
        """A lock this process cannot open blocks deletion only if its file exists."""
        failed_task = {
            "task_id": "unlockable-task",
            "state": const.TASK_STATE_FAILED,
            "progress": 0,
            "failed_stage": "worker",
        }

        for lock_file_exists, expected_status in ((False, 200), (True, 409)):
            with (
                self.subTest(lock_file_exists=lock_file_exists),
                tempfile.TemporaryDirectory() as storage,
            ):

                def refused_lock(lock_file):
                    # No worker runs a task without holding this file, so a
                    # missing file means no worker; an existing one may be held.
                    if lock_file_exists:
                        Path(lock_file).parent.mkdir(exist_ok=True)
                        Path(lock_file).touch()
                    lock = MagicMock()
                    lock.acquire.side_effect = PermissionError(
                        errno.EACCES, "Permission denied", lock_file
                    )
                    return lock

                with (
                    patch.object(
                        video_controller.utils,
                        "storage_dir",
                        side_effect=lambda sub_dir="", create=False: os.path.join(
                            storage, sub_dir
                        ),
                    ),
                    patch.object(
                        video_controller.tm, "FileLock", side_effect=refused_lock
                    ),
                    patch.object(
                        video_controller.sm.state, "get_task", return_value=failed_task
                    ),
                    patch.object(
                        video_controller.sm.state, "delete_task"
                    ) as delete_task,
                ):
                    try:
                        status = video_controller.delete_video(
                            self._request(), task_id="unlockable-task"
                        )["status"]
                    except HttpException as exc:
                        status = exc.status_code

                self.assertEqual(status, expected_status)
                self.assertEqual(delete_task.call_count, int(expected_status == 200))

    def test_get_and_delete_missing_task_return_404(self):
        """查询或删除未知任务都应返回一致的 404，而不是空成功响应。"""
        with patch.object(video_controller.sm.state, "get_task", return_value=None):
            for operation in (
                lambda: video_controller.get_task(
                    self._request(), task_id="missing", query=MagicMock()
                ),
                lambda: video_controller.delete_video(
                    self._request(), task_id="missing"
                ),
            ):
                with self.subTest(operation=operation):
                    with self.assertRaises(HttpException) as raised:
                        operation()
                    self.assertEqual(raised.exception.status_code, 404)


class TestVideoControllerCreateHTTP(unittest.TestCase):
    """验证越界字体在真实 HTTP 入口返回 403/404，而不是创建后台任务。

    行为变更（PR #1664）：create_task 的字体预检改走文件服务包装
    `_resolve_path_within_directory`，越界/穿越返回 403、字体缺失返回
    404，与同一文件里任务产物端点的错误码保持一致；400 只留给请求体
    数值校验等 ValueError 场景。
    """

    def setUp(self):
        self.original_app_config = dict(config.app)
        config.app["api_key"] = ""
        self.client = TestClient(asgi.app)

    def tearDown(self):
        config.app.clear()
        config.app.update(self.original_app_config)

    def test_video_request_rejects_font_path_traversal(self):
        with patch.object(video_controller.task_manager, "add_task") as add_task:
            response = self.client.post(
                "/api/v1/videos",
                json={"video_subject": "Coffee", "font_name": "../../README.md"},
            )

        self.assertEqual(response.status_code, 403)
        add_task.assert_not_called()


class TestVideoControllerListHTTP(unittest.TestCase):
    def test_task_page_size_is_bounded_before_state_scan(self):
        """A client cannot request an unbounded Redis scan and response body."""
        with (
            patch.dict(config.app, {"api_key": ""}),
            patch.object(
                video_controller.sm.state,
                "get_all_tasks",
                return_value=([], 0),
            ) as get_all,
        ):
            client = TestClient(asgi.app)
            allowed = client.get("/api/v1/tasks?page_size=1000")
            rejected = client.get("/api/v1/tasks?page_size=1001")

        self.assertEqual(allowed.status_code, 200)
        self.assertEqual(rejected.status_code, 400)
        get_all.assert_called_once_with(1, 1000)


class TestVideoControllerDeleteHTTP(unittest.TestCase):
    """DELETE /api/v1/tasks/{task_id} 的真实 HTTP 级回归测试。"""

    def setUp(self):
        self.original_app_config = dict(config.app)
        # 这些用例只验证任务删除协议；鉴权行为由独立测试覆盖。
        config.app["api_key"] = ""
        self.client = TestClient(asgi.app)

    def tearDown(self):
        config.app.clear()
        config.app.update(self.original_app_config)

    def _seed_completed_task(self, task_id: str) -> str:
        """创建一个已完成的任务，返回其存储目录路径。"""

        task_dir = utils.task_dir(task_id)
        video_path = os.path.join(task_dir, "final-1.mp4")
        Path(video_path).write_bytes(b"fake-video")
        sm.state.update_task(
            task_id,
            state=const.TASK_STATE_COMPLETE,
            progress=100,
            videos=[video_path],
            combined_videos=[video_path],
            cross_post_state=const.CROSS_POST_STATE_COMPLETE,
        )
        return task_dir

    def test_delete_completed_task_returns_success_response(self):
        """成功删除应返回 200, 且响应体必须是控制器的真实输出 (status/message/data)"""

        task_id = "http-delete-success-task"
        task_dir = self._seed_completed_task(task_id)

        try:
            response = self.client.delete(f"/api/v1/tasks/{task_id}")
        finally:
            shutil.rmtree(task_dir, ignore_errors=True)
            sm.state.delete_task(task_id)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {"status": 200, "message": "success", "data": None},
        )

    def test_deleted_task_lookup_returns_404(self):
        """删除后再次查询必须返回 404，确认任务确实从状态存储中移除，
        而不只是删除接口本身的响应格式正确。"""

        task_id = "http-delete-lookup-task"
        task_dir = self._seed_completed_task(task_id)

        try:
            delete_response = self.client.delete(f"/api/v1/tasks/{task_id}")
            self.assertEqual(delete_response.status_code, 200)

            lookup_response = self.client.get(f"/api/v1/tasks/{task_id}")
        finally:
            # 任务此时应已被删除；只清理可能残留的目录。
            shutil.rmtree(task_dir, ignore_errors=True)

        self.assertEqual(lookup_response.status_code, 404)

    def test_delete_failed_task_when_the_lock_directory_cannot_be_created(self):
        """A storage root that is not writable must not turn deletion into a 500."""

        task_id = "http-delete-unlockable-task"
        task_dir = utils.task_dir(task_id)
        Path(task_dir, "script.json").write_text("{}", encoding="utf-8")
        # What a queue worker leaves behind when it could not lock the task.
        sm.state.update_task(
            task_id,
            state=const.TASK_STATE_FAILED,
            failed_stage="worker",
            error="cannot lock the task directory",
        )
        lock_directory = video_controller.tm.task_lock_directory()
        makedirs = os.makedirs

        def refusing_makedirs(name, *args, **kwargs):
            # Root ignores chmod, so raise what a read-only storage root does.
            if os.fspath(name) == lock_directory:
                raise PermissionError(errno.EACCES, "Permission denied", lock_directory)
            return makedirs(name, *args, **kwargs)

        client = TestClient(asgi.app, raise_server_exceptions=False)
        try:
            with patch.object(os, "makedirs", refusing_makedirs):
                response = client.delete(f"/api/v1/tasks/{task_id}")
                lookup_response = client.get(f"/api/v1/tasks/{task_id}")
            directory_left = os.path.exists(task_dir)
        finally:
            shutil.rmtree(task_dir, ignore_errors=True)
            sm.state.delete_task(task_id)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(lookup_response.status_code, 404)
        self.assertFalse(directory_left)


class TestVideoControllerFiles(unittest.TestCase):
    @staticmethod
    def _request(range_header=None):
        headers = {"x-task-id": "request-123"}
        if range_header is not None:
            headers["Range"] = range_header
        return SimpleNamespace(headers=headers, method="GET")

    def test_upload_video_material_validates_complete_extension(self):
        """大写合法扩展名应接受，无点号伪扩展名应拒绝。"""
        upload = SimpleNamespace(
            filename=r"C:\videos\clip.MOV",
            file=BytesIO(b"video"),
        )
        with patch.object(
            material_upload,
            "save_material_upload",
            return_value="4fca18fce7344f3aa824777a40d45c8c.mov",
        ) as save_material:
            response = video_controller.upload_video_material_file(
                self._request(), upload
            )

        self.assertEqual(
            response["data"]["file"],
            "4fca18fce7344f3aa824777a40d45c8c.mov",
        )
        save_material.assert_called_once_with("clip.MOV", upload.file)

        invalid_upload = SimpleNamespace(
            filename="photojpg",
            file=BytesIO(b"not-an-image"),
        )
        with patch.object(
            material_upload,
            "save_material_upload",
            side_effect=material_upload.MaterialUploadError("unsupported format"),
        ):
            with self.assertRaises(HttpException) as raised:
                video_controller.upload_video_material_file(
                    self._request(), invalid_upload
                )
        self.assertEqual(raised.exception.status_code, 400)

    def test_upload_video_material_maps_service_failure_to_stable_500(self):
        upload = SimpleNamespace(filename="clip.mp4", file=BytesIO(b"video"))
        with patch.object(
            material_upload,
            "save_material_upload",
            side_effect=material_upload.MaterialServiceError(
                "C:\\sensitive\\storage is unavailable"
            ),
        ):
            with self.assertRaises(HttpException) as raised:
                video_controller.upload_video_material_file(self._request(), upload)

        self.assertEqual(raised.exception.status_code, 500)
        self.assertNotIn("sensitive", raised.exception.message)

    def test_stream_video_returns_requested_bytes(self):
        """Range 响应的正文和 Content-Range 必须与计算出的区间一致。"""

        async def consume(response):
            return b"".join([chunk async for chunk in response.body_iterator])

        with tempfile.TemporaryDirectory() as temp_dir:
            Path(temp_dir, "clip.mp4").write_bytes(b"0123456789")
            with patch.object(
                video_controller.utils,
                "task_dir",
                return_value=temp_dir,
            ):
                response = asyncio.run(
                    video_controller.stream_video(
                        self._request("bytes=2-5"), "clip.mp4"
                    )
                )
                body = asyncio.run(consume(response))

        self.assertEqual(response.status_code, 206)
        self.assertEqual(response.headers["content-range"], "bytes 2-5/10")
        self.assertEqual(response.headers["content-length"], "4")
        self.assertEqual(body, b"2345")

    def test_stream_video_without_range_returns_complete_response(self):
        """A normal GET must return the whole video as 200, not partial content."""

        async def consume(response):
            return b"".join([chunk async for chunk in response.body_iterator])

        with tempfile.TemporaryDirectory() as temp_dir:
            Path(temp_dir, "clip.mp4").write_bytes(b"0123456789")
            with patch.object(video_controller.utils, "task_dir", return_value=temp_dir):
                response = asyncio.run(
                    video_controller.stream_video(self._request(), "clip.mp4")
                )
                body = asyncio.run(consume(response))

        self.assertEqual(response.status_code, 200)
        self.assertNotIn("content-range", response.headers)
        self.assertEqual(response.headers["accept-ranges"], "bytes")
        self.assertEqual(response.headers["content-length"], "10")
        self.assertEqual(body, b"0123456789")

    def test_stream_video_keeps_file_open_after_response_is_created(self):
        """Streaming must not reopen a file after sending the headers."""

        async def consume(response):
            return b"".join([chunk async for chunk in response.body_iterator])

        with tempfile.TemporaryDirectory() as temp_dir:
            Path(temp_dir, "clip.mp4").write_bytes(b"0123456789")
            with patch.object(video_controller.utils, "task_dir", return_value=temp_dir):
                response = asyncio.run(
                    video_controller.stream_video(self._request("bytes=2-5"), "clip.mp4")
                )
                with patch("builtins.open", side_effect=OSError("file vanished")):
                    body = asyncio.run(consume(response))

        self.assertEqual(response.status_code, 206)
        self.assertEqual(response.headers["content-range"], "bytes 2-5/10")
        self.assertEqual(body, b"2345")

    def test_stream_video_returns_404_if_file_disappears_before_open(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            Path(temp_dir, "clip.mp4").write_bytes(b"video")
            with (
                patch.object(video_controller.utils, "task_dir", return_value=temp_dir),
                patch("builtins.open", side_effect=FileNotFoundError),
            ):
                with self.assertRaises(HttpException) as raised:
                    asyncio.run(video_controller.stream_video(self._request(), "clip.mp4"))

        self.assertEqual(raised.exception.status_code, 404)

    def test_download_video_uses_resolved_file(self):
        """下载响应应使用白名单目录解析后的真实路径和原始文件名。"""
        with tempfile.TemporaryDirectory() as temp_dir:
            video_path = Path(temp_dir, "final-1.mp4")
            video_path.write_bytes(b"video")
            with patch.object(
                video_controller.utils,
                "task_dir",
                return_value=temp_dir,
            ):
                response = asyncio.run(
                    video_controller.download_video(self._request(), "final-1.mp4")
                )

        # macOS 的 /var 是 /private/var 符号链接，安全解析会返回真实路径。
        self.assertEqual(response.path, os.path.realpath(video_path))
        self.assertEqual(response.filename, "final-1.mp4")
        self.assertEqual(response.media_type, "video/mp4")

    def test_download_video_encodes_content_disposition_filename(self):
        """
        下载文件名必须按 HTTP 标准编码。

        普通 ASCII 文件名继续使用兼容性更好的 filename 参数；只要名称包含
        空格、中文或响应头敏感符号，就应改用 UTF-8 filename*，避免浏览器下载
        失败、文件名乱码，或特殊字符破坏 Content-Disposition 响应头结构。
        """
        cases = (
            ("final-1.mp4", 'attachment; filename="final-1.mp4"'),
            ("video name.mp4", "attachment; filename*=utf-8''video%20name.mp4"),
            (
                "中文 视频.mp4",
                "attachment; filename*=utf-8''%E4%B8%AD%E6%96%87%20"
                "%E8%A7%86%E9%A2%91.mp4",
            ),
            (
                "name=draft;v1(test).mp4",
                "attachment; filename*=utf-8''name%3Ddraft%3Bv1%28test%29.mp4",
            ),
        )

        with tempfile.TemporaryDirectory() as temp_dir:
            with patch.object(
                video_controller.utils,
                "task_dir",
                return_value=temp_dir,
            ):
                for filename, expected_header in cases:
                    with self.subTest(filename=filename):
                        Path(temp_dir, filename).write_bytes(b"video")
                        response = asyncio.run(
                            video_controller.download_video(self._request(), filename)
                        )

                        self.assertEqual(
                            response.headers["content-disposition"],
                            expected_header,
                        )


class TestBuildRedisUrl(unittest.TestCase):
    def test_no_password_omits_auth_segment(self):
        """None and empty-string passwords must not embed a literal 'None' or ':@'."""
        from app.controllers.v1.video import _build_redis_url

        self.assertEqual(
            _build_redis_url("localhost", 6379, 0, None),
            "redis://localhost:6379/0",
        )
        self.assertEqual(
            _build_redis_url("localhost", 6379, 0, ""),
            "redis://localhost:6379/0",
        )

    def test_password_is_included_in_url(self):
        from app.controllers.v1.video import _build_redis_url

        self.assertEqual(
            _build_redis_url("redis-host", 6380, 1, "s3cr3t"),
            "redis://:s3cr3t@redis-host:6380/1",
        )

    def test_reserved_characters_in_password_round_trip_through_redis_url(self):
        from app.controllers.v1.video import _build_redis_url

        password = "p@ss:/?#% word"
        url = _build_redis_url("redis-host", 6380, 1, password)

        self.assertEqual(
            redis.Redis.from_url(url).connection_pool.connection_kwargs["password"],
            password,
        )

    def test_ipv6_host_round_trips_through_redis_url(self):
        from app.controllers.v1.video import _build_redis_url

        url = _build_redis_url("::1", 6380, 1, None)
        connection = redis.Redis.from_url(url).connection_pool.connection_kwargs

        self.assertEqual(connection["host"], "::1")
        self.assertEqual(connection["port"], 6380)
        self.assertEqual(connection["db"], 1)


if __name__ == "__main__":
    unittest.main()
