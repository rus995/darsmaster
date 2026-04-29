"""
Google Drive download — works with public links, no service account needed.

Uses gdown to handle Google Drive's download flow (including large file
virus scan confirmation pages).

Then FFmpeg extracts audio — the video is deleted immediately after,
so only the small audio file remains on disk.
"""

import os
import re
import subprocess
import requests


def extract_file_id(url: str) -> str:
    """Extract file ID from Google Drive URL."""
    match = re.search(r"/file/d/([a-zA-Z0-9_-]+)", url)
    if match:
        return match.group(1)

    match = re.search(r"[?&]id=([a-zA-Z0-9_-]+)", url)
    if match:
        return match.group(1)

    raise ValueError(f"Cannot extract file ID from URL: {url}")


def _get_chrome_cookies():
    """Get Google cookies from Chrome browser for authenticated downloads."""
    try:
        import browser_cookie3
        return browser_cookie3.chrome(domain_name='.google.com')
    except Exception:
        return None


def _download_with_cookies(file_id, output_path, cookies):
    """Download from Google Drive using authenticated Chrome cookies."""
    session = requests.Session()
    session.cookies = cookies

    url = f"https://drive.google.com/uc?export=download&id={file_id}"
    resp = session.get(url, stream=True, allow_redirects=True)

    # Handle virus scan confirmation for large files
    for key, value in resp.cookies.items():
        if key.startswith('download_warning'):
            url = f"https://drive.google.com/uc?export=download&confirm={value}&id={file_id}"
            resp = session.get(url, stream=True, allow_redirects=True)
            break

    if resp.status_code != 200:
        return False

    # Check if we got HTML error page instead of binary file
    content_type = resp.headers.get('content-type', '')
    if 'text/html' in content_type:
        return False

    total = int(resp.headers.get('content-length', 0))
    downloaded = 0
    with open(output_path, 'wb') as f:
        for chunk in resp.iter_content(chunk_size=8192):
            f.write(chunk)
            downloaded += len(chunk)
            if total > 0:
                pct = downloaded / total * 100
                print(f"\r[Google Drive] Downloading: {pct:.0f}% ({downloaded//(1024*1024)}MB)", end="", flush=True)
    print()
    return os.path.exists(output_path) and os.path.getsize(output_path) > 10000


def download_as_audio(gdrive_url: str, output_path: str,
                      sample_rate: int = 16000, **kwargs) -> str:
    """
    Download video from Google Drive and extract audio only.
    Uses Chrome cookies for authenticated access (bypasses rate limits).
    Falls back to gdown if cookies fail.
    """
    file_id = extract_file_id(gdrive_url)

    output_dir = os.path.dirname(output_path) or "."
    os.makedirs(output_dir, exist_ok=True)
    tmp_video = os.path.join(output_dir, f"_tmp_{file_id[:8]}.video")

    # Try authenticated download with Chrome cookies first
    cookies = _get_chrome_cookies()
    downloaded = False

    if cookies:
        print(f"[Google Drive] Downloading with auth cookies...")
        downloaded = _download_with_cookies(file_id, tmp_video, cookies)

    # Fallback to gdown with cookies
    if not downloaded:
        import gdown
        print(f"[Google Drive] Downloading with gdown (cookies=True)...")
        download_url = f"https://drive.google.com/uc?id={file_id}"
        result = gdown.download(url=download_url, output=tmp_video, quiet=False, use_cookies=True)
        if not result or not os.path.exists(tmp_video):
            raise RuntimeError(f"Failed to download from Google Drive: {gdrive_url}")

    video_size_mb = os.path.getsize(tmp_video) / (1024 * 1024)
    print(f"[Google Drive] Downloaded: {video_size_mb:.0f} MB")

    # Extract audio with FFmpeg
    print(f"[Google Drive] Extracting audio (video will be deleted)...")
    cmd = [
        "ffmpeg", "-i", tmp_video,
        "-vn",
        "-acodec", "pcm_s16le",
        "-ar", str(sample_rate),
        "-ac", "1",
        "-y",
        output_path
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)

    # Delete video immediately
    os.unlink(tmp_video)

    if result.returncode != 0:
        raise RuntimeError(f"FFmpeg error: {result.stderr}")

    audio_size_mb = os.path.getsize(output_path) / (1024 * 1024)
    print(f"[Google Drive] Audio: {audio_size_mb:.1f} MB (video deleted)")

    return output_path


if __name__ == "__main__":
    import sys

    if len(sys.argv) < 2:
        print("Usage: python gdrive.py <google_drive_url> [output_path]")
        sys.exit(1)

    url = sys.argv[1]
    output = sys.argv[2] if len(sys.argv) > 2 else "output/test_audio.wav"
    result = download_as_audio(url, output)
    print(f"\nAudio saved: {result}")
