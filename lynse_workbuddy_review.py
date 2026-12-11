"""WorkBuddy's temporary reviewer identity and synthetic MCP data."""
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import os
import re
import secrets
import time
from urllib.parse import urlsplit

from lynse import build_organize_plan


REVIEW_SUBJECT = "review:workbuddy"
REVIEW_NAME = "灵光记审核账号"
CALLBACK_DOMAINS = (".workbuddy.cn", ".workbuddy.ai", ".codebuddy.cn")
CALLBACK_HOSTS = {"copilot.tencent.com", "staging-codebuddy.tencent.com"}
WORKBUDDY_DESKTOP_CALLBACK = "workbuddy://workbuddy/mcp/connector%3Alynse/oauth/callback"


@dataclass(frozen=True)
class WorkBuddyReview:
    phone: str = field(repr=False)
    code: str = field(repr=False)
    expires: float

    def __post_init__(self):
        if not re.fullmatch(r"1[3-9][0-9]{9}", self.phone) or not re.fullmatch(r"(?:[0-9]{4}|[0-9]{6})", self.code):
            raise ValueError("WorkBuddy review requires an 11-digit mainland mobile identifier and a 4- or 6-digit code")

    @classmethod
    def from_env(cls):
        phone = os.getenv("LYNSE_WORKBUDDY_REVIEW_PHONE", "")
        code = os.getenv("LYNSE_WORKBUDDY_REVIEW_CODE", "")
        expires_at = os.getenv("LYNSE_WORKBUDDY_REVIEW_EXPIRES_AT", "")
        if not any((phone, code, expires_at)):
            return None
        try:
            expires = datetime.fromisoformat(expires_at)
            if expires.tzinfo is None:
                raise ValueError()
        except ValueError:
            raise ValueError("Set LYNSE_WORKBUDDY_REVIEW_EXPIRES_AT to an ISO 8601 timestamp with a timezone") from None
        return cls(phone, code, expires.timestamp())

    def generation(self, key):
        # Changing the code, number or expiry invalidates previously issued reviewer grants.
        record = json.dumps([self.phone, self.code, self.expires]).encode()
        return hmac.new(key.encode(), b"workbuddy-review:" + record, hashlib.sha256).hexdigest()

    def permits(self, redirect_uri):
        if self.expires <= time.time():
            return False
        if redirect_uri == WORKBUDDY_DESKTOP_CALLBACK:
            return True
        uri = urlsplit(redirect_uri)
        host = uri.hostname or ""
        return (uri.scheme == "https"
                and uri.port in (None, 443) and not (uri.username or uri.password)
                and (host in CALLBACK_HOSTS or host.endswith(CALLBACK_DOMAINS)))


def review_dataset(now):
    recorded_at = datetime.fromtimestamp(now, timezone.utc)
    meetings = {
        "review-product": {
            "id": "review-product", "originalFilename": "产品评审", "bizDuration": 120,
            "conclusionId": "review-product-conclusion",
            "recordStartTime": recorded_at.isoformat(), "folderId": "", "folderName": "",
        },
        "review-weekly": {
            "id": "review-weekly", "originalFilename": "项目周会", "bizDuration": 60,
            "conclusionId": "review-weekly-conclusion",
            "recordStartTime": (recorded_at - timedelta(days=1)).isoformat(),
            "folderId": "", "folderName": "",
        },
    }
    todos = {
        "review-todo-1": {"todoId": "review-todo-1", "fileId": "review-product",
                          "originalFilename": "产品评审", "todoContent": "补齐版本验收清单", "isCompleted": 0},
        "review-todo-2": {"todoId": "review-todo-2", "fileId": "review-weekly",
                          "originalFilename": "项目周会", "todoContent": "汇总上周进度", "isCompleted": 1},
    }
    return {"meetings": meetings, "folders": {}, "todos": todos}


class WorkBuddyReviewAPI:
    """Each authorization gets its own fixture data, with no upstream client."""

    CONTENT = {
        "review-product": ("本次评审确认优先完善会议搜索和文件夹整理。待办：补齐版本验收清单。",
                           "林晓：先验收会议搜索。陈晨：我会补齐版本验收清单，再验证文件夹整理。"),
        "review-weekly": ("本周将完成连接器联调，上周进度已汇总。",
                          "周宁：上周进度已汇总。林晓：本周继续完成连接器联调。"),
    }

    def __init__(self, store, grant_id, expires):
        self.store, self.grant_id, self.expires = store, grant_id, expires

    def _data(self, db=None):
        data = (self.store.get("review-data", self.grant_id) if db is None
                else self.store.read(db, "review-data", self.grant_id))
        if data is None:
            raise ValueError("Review data expired. Reconnect from WorkBuddy.")
        return data

    @staticmethod
    def _result(data):
        return {"code": 200, "data": data}

    def _page(self, items, page, size):
        start = (page - 1) * size
        return self._result(items[start:start + size]) | {"total": len(items)}

    def get_current_customer(self):
        return self._result({"id": REVIEW_SUBJECT, "nickname": REVIEW_NAME})

    @staticmethod
    def _meetings(data, days):
        cutoff = datetime.now(timezone.utc) - timedelta(days=days) if days is not None else None
        return [item for item in data["meetings"].values()
                if cutoff is None or datetime.fromisoformat(item["recordStartTime"]) >= cutoff]

    def list_files_by_time_range(self, days):
        return self._result(self._meetings(self._data(), days))

    def search_files(self, keyword, page, page_size):
        items = [row for row in self._data()["meetings"].values()
                 if keyword.casefold() in row["originalFilename"].casefold()]
        return self._page(items, page, page_size)

    def get_file_info(self, file_id):
        item = self._data()["meetings"].get(file_id)
        if item is None:
            raise ValueError("Meeting is unavailable in the WorkBuddy review data.")
        return self._result(item)

    def get_conclusion(self, file_id, *, first_only=True, include_mind_map=False):
        self.get_file_info(file_id)
        return self._result(self.CONTENT[file_id][0])

    def get_transcription_text(self, file_id):
        self.get_file_info(file_id)
        return self._result(self.CONTENT[file_id][1])

    def get_outline(self, file_id):
        title = self.get_file_info(file_id)["data"]["originalFilename"]
        return self._result(f"# {title}\n\n{self.CONTENT[file_id][0]}")

    def list_folders(self):
        return self._result(list(self._data()["folders"].values()))

    def list_todos(self, status, page_num, page_size):
        items = [item for item in self._data()["todos"].values()
                 if status == "all" or bool(item["isCompleted"]) == (status == "done")]
        return self._page(items, page_num, page_size)

    @staticmethod
    def _add_folder(data, folder_data):
        folder_id = "review-folder-" + secrets.token_hex(8)
        folder = {"id": folder_id, "folderId": folder_id, **folder_data}
        data["folders"][folder_id] = folder
        return folder

    def create_folder(self, folder_data):
        with self.store.transaction() as db:
            data = self._data(db)
            folder = self._add_folder(data, folder_data)
            self.store.write(db, "review-data", self.grant_id, data, self.expires)
        return self._result(folder)

    @staticmethod
    def _move(data, file_ids, folder_id):
        folder = data["folders"].get(folder_id)
        if folder_id and folder is None:
            raise ValueError("Folder is unavailable in the WorkBuddy review data.")
        for file_id in file_ids:
            if file_id not in data["meetings"]:
                raise ValueError("Meeting is unavailable in the WorkBuddy review data.")
            data["meetings"][file_id].update(folderId=folder_id, folderName=folder["folderName"] if folder else "")

    def change_folder(self, payload):
        with self.store.transaction() as db:
            data = self._data(db)
            self._move(data, payload["fileIds"], payload["newFolderId"])
            self.store.write(db, "review-data", self.grant_id, data, self.expires)
        return self._result(True)

    def organize_meetings(self, days, execute, include_no_conclusion, yes=False):
        with self.store.transaction() as db:
            data = self._data(db)
            plan = build_organize_plan(self._meetings(data, days), list(data["folders"].values()),
                                       include_no_conclusion=include_no_conclusion)
            if days is not None:
                plan["scope"]["days"] = days
            if not execute:
                return plan
            if not yes:
                raise ValueError("Confirm the organization plan before applying it.")
            created = []
            for target in plan["folders"]:
                folder_id = target["target_folder_id"]
                if target["action"] == "CREATE":
                    folder = self._add_folder(data, {"folderName": target["target_folder_name"], "color": target["color"]})
                    folder_id = folder["id"]
                    created.append({"id": folder_id, "name": folder["folderName"], "category": target["category"]})
                self._move(data, target["meeting_ids"], folder_id)
            self.store.write(db, "review-data", self.grant_id, data, self.expires)
            moved = plan["totals"]["to_move"]
            return {"mode": "execute", "code": 200, "scope": plan["scope"], "results": {
                "folders_created": created, "folders_reused": len(plan["folders"]) - len(created),
                "moves_attempted": moved, "moves_succeeded": moved, "errors": [],
            }}

    def _unavailable(self, *args, **kwargs):
        raise ValueError("This operation is unavailable in the WorkBuddy review data.")

    get_recording_marks = list_mark_images = get_mark_image_url = get_audio_file = _unavailable
    get_transcription_status = transcribe_file = auto_transcribe_new_recordings = _unavailable
    delete_todos = clear_completed_todos = _unavailable
