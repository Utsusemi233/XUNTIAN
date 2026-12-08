"""Archive the named QQ group daily. 满仓红 uses the existing WeChat snapshot task."""
import json
import os
import time
from datetime import datetime
from pathlib import Path
from urllib.request import ProxyHandler, build_opener

from capture import _qce_call
from data_pipeline import DB, TZ, read

GROUP = "2152054803"
ARCHIVE = DB.parent / "xiaoxuejia"
EXPORTS = DB.parent / "qce_exports"
STATE = ARCHIVE / "cursor.json"
# End of the previously completed 11/4 four-group export.
FIRST_START = "2026-11-04T15:22:47+08:00"


def save(value):
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, STATE)


def run():
    ARCHIVE.mkdir(exist_ok=True)
    state = read(STATE) if STATE.exists() else {"through": FIRST_START}
    security = read(DB.parent / "runtime-config.json")["qceSecurityPath"]
    opener = build_opener(ProxyHandler({}))
    job = state.get("pending")
    if not job:
        end = datetime.now(TZ).replace(microsecond=0)
        start = int(datetime.fromisoformat(state["through"]).timestamp())
        if int(end.timestamp()) <= start:
            return
        body = {
            "peer": {"chatType": 2, "peerUid": GROUP, "peerUin": GROUP, "guildId": ""},
            "sessionName": "霄学家日存_" + end.strftime("%Y%m%dT%H%M%S"),
            "format": "JSON",
            "filter": {"startTime": start, "endTime": int(end.timestamp()), "includeRecalled": True},
            "options": {
                "batchSize": 5000, "includeResourceLinks": True, "includeSystemMessages": True,
                "filterPureImageMessages": False, "preferGroupMemberName": True,
                "skipDownloadResourceTypes": ["image", "audio", "video", "file"],
                "outputDir": str(EXPORTS),
            },
        }
        created = _qce_call(opener, security, "/api/messages/export", body)
        job = {"task_id": created["taskId"], "file": created["fileName"], "end": end.isoformat()}
        state["pending"] = job
        save(state)

    deadline = time.monotonic() + 360
    while True:
        observed = _qce_call(opener, security, "/api/tasks/" + job["task_id"])
        status = observed["status"]
        if status == "completed":
            break
        if status in ("failed", "cancelled"):
            state["last_failure"] = {**job, "status": status}
            del state["pending"]
            save(state)
            raise RuntimeError("QQ 导出任务" + status)
        if time.monotonic() >= deadline:
            raise TimeoutError("下次运行从原导出任务接续")
        time.sleep(2)
    path = EXPORTS / Path(job["file"]).name
    batch = read(path)
    if str(batch["chatInfo"]["peerUid"]) != GROUP:
        raise ValueError("原件群号不符")
    result = {"from": state["through"], "through": job["end"], "original": str(path),
              "messages": len(batch["messages"]), "task_id": job["task_id"]}
    save(result)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    run()
