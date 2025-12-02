import asyncio
import json
import re
import subprocess
from pathlib import Path
from typing import Any, Dict, Optional


class AudioSourceDetector:
    """Detects what's currently playing and tries to get the full audio."""

    def __init__(self):
        self.last_detected_source = None
        self.is_hyprland = self._check_hyprland()

    def _check_hyprland(self) -> bool:
        """Check if we're running on Hyprland."""
        try:
            result = subprocess.run(
                ["hyprctl", "version"], capture_output=True, timeout=1
            )
            return result.returncode == 0
        except:
            return False

    def detect_playing_source(self) -> Optional[Dict[str, Any]]:
        """
        Detects what audio is currently playing on the system.
        Returns info about the source (browser, spotify, youtube, etc.)
        """
        try:
            # Use pactl to get all audio sink inputs (playing sources)
            result = subprocess.run(
                ["pactl", "list", "sink-inputs"],
                capture_output=True,
                text=True,
                timeout=2,
            )

            if result.returncode != 0:
                return None

            output = result.stdout

            # Look for application.name and media.name fields
            app_match = re.search(r'application\.name = "([^"]+)"', output)
            media_match = re.search(r'media\.name = "([^"]+)"', output)

            if not app_match:
                return None

            app_name = app_match.group(1)
            media_name = media_match.group(1) if media_match else ""

            source_info = {
                "app_name": app_name,
                "media_name": media_name,
                "type": self._classify_source(app_name, media_name),
            }

            # Try to get more specific info based on the source type
            if "youtube" in media_name.lower():
                source_info.update(self._detect_youtube(app_name, media_name))
            elif "spotify" in app_name.lower():
                source_info.update(self._detect_spotify())
            elif any(x in app_name.lower() for x in ["zoom", "meet", "teams"]):
                source_info["type"] = "meeting"

            return source_info

        except Exception as e:
            print(f"⚠ Error detecting audio source: {e}")
            return None

    def _classify_source(self, app_name: str, media_name: str) -> str:
        """Classify the type of audio source."""
        app_lower = app_name.lower()
        media_lower = media_name.lower()

        if any(
            x in app_lower
            for x in ["firefox", "chrome", "chromium", "brave", "librewolf", "floorp"]
        ):
            if "youtube" in media_lower:
                return "youtube"
            elif "spotify" in media_lower:
                return "spotify_web"
            elif any(x in media_lower for x in ["zoom", "meet", "teams"]):
                return "meeting"
            return "browser"
        elif "spotify" in app_lower:
            return "spotify"
        elif any(x in app_lower for x in ["zoom", "meet", "teams", "slack", "discord"]):
            return "meeting"
        else:
            return "unknown"

    def _detect_youtube(self, app_name: str, media_name: str) -> Dict[str, Any]:
        """
        Try to detect YouTube video from browser.
        Strategy:
        1. Try to get URL from Firefox (check clipboard, history, or active tab)
        2. Fall back to searching by title using yt-dlp
        """
        result = {}

        # Try to extract URL from window title/class using hyprctl
        if self.is_hyprland and "firefox" in app_name.lower():
            try:
                # Get active Firefox window
                hypr_result = subprocess.run(
                    ["hyprctl", "clients", "-j"],
                    capture_output=True,
                    text=True,
                    timeout=2,
                )

                if hypr_result.returncode == 0:
                    clients = json.loads(hypr_result.stdout)

                    # Find Firefox window with YouTube in title
                    for client in clients:
                        if (
                            client.get("class", "").lower() == "firefox"
                            and "youtube" in client.get("title", "").lower()
                        ):

                            window_title = client.get("title", "")

                            # Try to extract video ID from title (rarely works but worth trying)
                            # Firefox sometimes includes URL fragments
                            url_match = re.search(
                                r"youtube\.com/watch\?v=([a-zA-Z0-9_-]{11})",
                                window_title,
                            )

                            if url_match:
                                video_id = url_match.group(1)
                                result["youtube_id"] = video_id
                                result["youtube_url"] = (
                                    f"https://www.youtube.com/watch?v={video_id}"
                                )
                                print(
                                    f"✓ Found YouTube URL from window title: {result['youtube_url']}"
                                )
                                return result

                            break

            except Exception as e:
                print(f"⚠ Could not check Hyprland windows: {e}")

        # If we still don't have a URL, extract video title for search
        if not result.get("youtube_url"):
            # Clean up the media name to extract just the video title
            # Format is usually: "Video Title - YouTube"
            video_title = media_name

            # Remove " - YouTube" suffix
            video_title = re.sub(
                r"\s*-\s*YouTube\s*$", "", video_title, flags=re.IGNORECASE
            )
            # Remove " — Mozilla Firefox" suffix if present
            video_title = re.sub(
                r"\s*—\s*Mozilla Firefox\s*$", "", video_title, flags=re.IGNORECASE
            )

            if video_title.strip():
                result["video_title"] = video_title.strip()
                print(f"📝 Extracted YouTube title for search: '{video_title.strip()}'")

        return result

    def _detect_spotify(self) -> Dict[str, Any]:
        """Try to get current Spotify track info via D-Bus or playerctl."""
        try:
            # Try playerctl first (more reliable)
            result = subprocess.run(
                [
                    "playerctl",
                    "-p",
                    "spotify",
                    "metadata",
                    "--format",
                    "{{title}}|||{{artist}}",
                ],
                capture_output=True,
                text=True,
                timeout=1,
            )

            if result.returncode == 0:
                parts = result.stdout.strip().split("|||")
                if len(parts) == 2:
                    return {"track_title": parts[0], "track_artist": parts[1]}

            # Fallback to D-Bus
            result = subprocess.run(
                [
                    "dbus-send",
                    "--print-reply",
                    "--dest=org.mpris.MediaPlayer2.spotify",
                    "/org/mpris/MediaPlayer2",
                    "org.freedesktop.DBus.Properties.Get",
                    "string:org.mpris.MediaPlayer2.Player",
                    "string:Metadata",
                ],
                capture_output=True,
                text=True,
                timeout=2,
            )

            if result.returncode == 0:
                output = result.stdout
                title_match = re.search(
                    r'xesam:title.*?string "(.*?)"', output, re.DOTALL
                )
                artist_match = re.search(
                    r'xesam:artist.*?string "(.*?)"', output, re.DOTALL
                )

                if title_match:
                    return {
                        "track_title": title_match.group(1),
                        "track_artist": (
                            artist_match.group(1) if artist_match else "Unknown"
                        ),
                    }

        except Exception as e:
            print(f"⚠ Could not detect Spotify track: {e}")

        return {}


class AudioDownloader:
    """Downloads full audio from detected sources for transcription."""

    def __init__(self, cache_dir: Path = Path.home() / ".cache" / "omasign" / "audio"):
        self.cache_dir = cache_dir
        self.cache_dir.mkdir(parents=True, exist_ok=True)

    async def download_audio(self, source_info: Dict[str, Any]) -> Optional[Path]:
        """
        Downloads the full audio file based on the source info.
        Returns path to the downloaded audio file.
        """
        source_type = source_info.get("type")

        if source_type == "youtube":
            # Try URL first, then fall back to title search
            if "youtube_url" in source_info:
                return await self._download_youtube_by_url(source_info["youtube_url"])
            elif "video_title" in source_info:
                return await self._download_youtube_by_title(source_info["video_title"])

        elif source_type in ["spotify", "spotify_web"]:
            print("ℹ️ Spotify detected - live transcription only (no download)")
            return None
        elif source_type == "meeting":
            print("ℹ️ Meeting detected - live transcription only")
            return None
        else:
            print(f"ℹ️ Unknown source type: {source_type} - using live transcription")
            return None

    async def _download_youtube_by_url(self, url: str) -> Optional[Path]:
        """Download audio from YouTube video using yt-dlp with URL."""
        try:
            print(f"📥 Downloading audio from URL: {url}")

            video_id = url.split("v=")[-1].split("&")[0]
            output_file = self.cache_dir / f"{video_id}.wav"

            # Check if already cached
            if output_file.exists():
                print(f"✓ Using cached audio: {output_file}")
                return output_file

            # Download in background
            loop = asyncio.get_event_loop()
            result = await loop.run_in_executor(None, self._run_ytdlp, url, output_file)

            if result:
                print(f"✓ Downloaded audio: {output_file}")
                return output_file

        except Exception as e:
            print(f"✗ Error downloading from URL: {e}")

        return None

    async def _download_youtube_by_title(self, title: str) -> Optional[Path]:
        """
        Download audio from YouTube by searching for the title.
        Uses yt-dlp's built-in search feature.
        """
        try:
            print(f"🔍 Searching YouTube for: '{title}'")

            # Create a safe filename from title
            safe_title = re.sub(r"[^\w\s-]", "", title).strip()
            safe_title = re.sub(r"[-\s]+", "_", safe_title)[:50]
            output_file = self.cache_dir / f"{safe_title}.wav"

            # Check if already cached
            if output_file.exists():
                print(f"✓ Using cached audio: {output_file}")
                return output_file

            # Use yt-dlp's search feature: "ytsearch:query"
            search_query = f"ytsearch1:{title}"  # ytsearch1 = get first result

            loop = asyncio.get_event_loop()
            result = await loop.run_in_executor(
                None, self._run_ytdlp, search_query, output_file
            )

            if result:
                print(f"✓ Downloaded audio by title search: {output_file}")
                return output_file

        except Exception as e:
            print(f"✗ Error downloading by title: {e}")

        return None

    def _run_ytdlp(self, url_or_query: str, output_file: Path) -> bool:
        """
        Run yt-dlp synchronously (to be called in executor).
        Returns True if successful.
        """
        try:
            result = subprocess.run(
                [
                    "yt-dlp",
                    "-x",  # Extract audio
                    "--audio-format",
                    "wav",
                    "--audio-quality",
                    "0",  # Best quality
                    # Resample to 16kHz mono for Whisper
                    "--postprocessor-args",
                    "ffmpeg:-ar 16000 -ac 1",
                    "-o",
                    str(output_file.with_suffix("")),  # Output without extension
                    "--no-playlist",  # Don't download playlists
                    "--max-downloads",
                    "1",  # Only first result for searches
                    url_or_query,
                ],
                capture_output=True,
                text=True,
                timeout=120,  # 2 minute timeout
            )

            if result.returncode == 0 and output_file.exists():
                return True
            else:
                print(f"✗ yt-dlp failed: {result.stderr[:200]}")
                return False

        except subprocess.TimeoutExpired:
            print("✗ Download timeout - video might be too long")
            return False
        except Exception as e:
            print(f"✗ Error running yt-dlp: {e}")
            return False
