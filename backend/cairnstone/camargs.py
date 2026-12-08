"""The camera recorder's ffmpeg command (no other imports: the recorder runs as its own restricted account)."""


def ffmpeg_args(url: str, out_dir: str, live_dir: str) -> list[str]:
    """The recorder's ffmpeg command (pure; unit tested)."""
    return ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin",
            *(["-rtsp_transport", "tcp"] if url.startswith("rtsp") else []), "-timeout", "10000000", "-i", url,
            # recordings: the stream as it comes, 5-minute files, playable while they're still written
            "-map", "0:v:0", "-map", "0:a:0?", "-c:v", "copy", "-c:a", "aac", "-f", "segment", "-segment_time", "300",
            "-segment_format", "mp4", "-segment_format_options", "movflags=+frag_keyframe+empty_moov+default_base_moof",
            "-reset_timestamps", "1", "-strftime", "1", f"{out_dir}/%Y-%m-%d/%H-%M-%S.mp4",
            # live view: one small picture a second
            "-map", "0:v:0", "-vf", "fps=1,scale=640:-2", "-q:v", "6", "-update", "1", "-y", f"{live_dir}/live.jpg"]


def day_folders(out_dir: str) -> list[str]:
    """Today's and tomorrow's folders (made ahead: ffmpeg's segment writer doesn't create folders)."""
    import os
    import time
    return [os.path.join(out_dir, time.strftime("%Y-%m-%d", time.localtime(time.time() + d * 86400))) for d in (0, 1)]
