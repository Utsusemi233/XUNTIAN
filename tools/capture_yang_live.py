"""Record new public streams from the teacher's room for timestamped chart review."""
import json
import subprocess
import sys
import urllib.request
from datetime import datetime
from pathlib import Path


ROOM = "27830673"
UID = 3493142558935583
ROOM_URL = f"https://live.bilibili.com/{ROOM}"
TOOLS = Path(__file__).resolve().parents[2] / "originals/notebook/E_Xuntian/Tools/video-learning"
VIDEOS = Path.home() / "Documents/videos"


def now():
    return datetime.now().astimezone()


def capture():
    request = urllib.request.Request(
        f"https://api.live.bilibili.com/room/v1/Room/room_init?id={ROOM}",
        headers={"User-Agent": "Mozilla/5.0", "Referer": ROOM_URL},
    )
    with urllib.request.urlopen(request, timeout=15) as response:
        room = json.load(response)
    if room.get("code") != 0 or int(room["data"]["uid"]) != UID:
        raise RuntimeError("直播间身份或状态未核实")
    info = room["data"]
    if info["live_status"] != 1:
        return 0
    # Use the broadcast start as its directory key, including across midnight.
    started = datetime.fromtimestamp(info["live_time"]).astimezone()
    directory = VIDEOS / f"bilibili-猛赚yang-{started:%Y%m%d}" / f"场次-{started:%H%M%S}"
    directory.mkdir(parents=True, exist_ok=True)
    joined = now()
    stem = directory / f"接入-{joined:%Y%m%d-%H%M%S}"
    record = {"房间": ROOM_URL, "主播UID": UID, "开播": started.isoformat(), "接入尝试": joined.isoformat()}
    manifest = stem.with_suffix(".json")
    manifest.write_text(json.dumps(record, ensure_ascii=False), encoding="utf8")
    source = subprocess.run(
        [str(TOOLS / "yt-dlp.exe"), "--no-playlist", "--socket-timeout", "15",
         "--retries", "1", "-f", "best", "--get-url", ROOM_URL],
        capture_output=True, timeout=75, creationflags=subprocess.CREATE_NO_WINDOW,
    )
    if source.returncode or not source.stdout.strip():
        record["状态"] = "未取得公开流，下一次开播检查重试"
        manifest.write_text(json.dumps(record, ensure_ascii=False), encoding="utf8")
        return 1
    stream = source.stdout.decode("utf8").splitlines()[0].strip()
    ffmpeg = next((TOOLS / "ffmpeg").glob("*/bin/ffmpeg.exe"))
    record["录制起点"] = now().isoformat()
    manifest.write_text(json.dumps(record, ensure_ascii=False), encoding="utf8")
    with open(stem.with_suffix(".mkv"), "xb") as output:
        result = subprocess.run(
            [str(ffmpeg), "-nostdin", "-hide_banner", "-loglevel", "error",
             "-rw_timeout", "30000000", "-user_agent", "Mozilla/5.0",
             "-headers", f"Referer: {ROOM_URL}\r\n", "-i", stream,
             "-map", "0:v:0", "-map", "0:a:0", "-c", "copy", "-f", "matroska", "pipe:1"],
            stdout=output, stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW,
        )
    record.update(录制结束=now().isoformat(), 返回码=result.returncode,
                  文件字节=stem.with_suffix(".mkv").stat().st_size)
    manifest.write_text(json.dumps(record, ensure_ascii=False), encoding="utf8")
    return result.returncode or (0 if record["文件字节"] else 1)


if __name__ == "__main__":
    sys.exit(capture())
