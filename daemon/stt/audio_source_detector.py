import asyncio
import json
import re
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional


class AudioSourceDetector:
    """Detects what's currently playing and tries to get the full audio."""

    def __init__(self):
        self.last_detected_source = None
        self.is_hyprland = self._check_hyprland()

    def _check_hyprland(self) -> bool:
        """Check if we're running on Hyprland."""
        try:
            result = subprocess.run(["hyprctl", "version"], capture_output=True, timeout=1)
            return result.returncode == 0
        except:
            return False

    def _get_all_sink_inputs(self) -> List[Dict[str, Any]]:
        """
        Get all audio sink inputs with their status.
        Returns a list of sources with app name, media name, and playing status.
        """
        try:
            result = subprocess.run(
                ["pactl", "list", "sink-inputs"],
                capture_output=True,
                text=True,
                timeout=2,
            )

            if result.returncode != 0:
                return []

            sources = []
            current_source: Dict[str, Any] = {}

            for line in result.stdout.split("\n"):
                line = line.strip()

                # New sink input starts
                if line.startswith("Sink Input #"):
                    if current_source:
                        sources.append(current_source)
                    current_source = {"is_corked": True}  # Default to paused/corked

                # Check if corked (paused)
                elif "Corked:" in line:
                    current_source["is_corked"] = "yes" in line.lower()

                # Get application name
                elif "application.name" in line:
                    match = re.search(r'"([^"]+)"', line)
                    if match:
                        current_source["app_name"] = match.group(1)

                # Get media name
                elif "media.name" in line:
                    match = re.search(r'"([^"]+)"', line)
                    if match:
                        current_source["media_name"] = match.group(1)

            # Don't forget the last source
            if current_source and current_source.get("app_name"):
                sources.append(current_source)

            return sources

        except Exception as e:
            print(f"⚠ Error getting sink inputs: {e}")
            return []

    def _get_mpris_players(self) -> List[Dict[str, Any]]:
        """
        Get MPRIS players and their status using playerctl.
        This gives us more accurate playback state information.
        """
        try:
            # Get list of all players
            result = subprocess.run(
                ["playerctl", "-l"],
                capture_output=True,
                text=True,
                timeout=2,
            )

            if result.returncode != 0:
                return []

            players = []
            for player_name in result.stdout.strip().split("\n"):
                if not player_name:
                    continue

                # Get status
                status_result = subprocess.run(
                    ["playerctl", "-p", player_name, "status"],
                    capture_output=True,
                    text=True,
                    timeout=1,
                )

                status = (
                    status_result.stdout.strip().lower()
                    if status_result.returncode == 0
                    else "stopped"
                )

                # Get metadata
                metadata_result = subprocess.run(
                    [
                        "playerctl",
                        "-p",
                        player_name,
                        "metadata",
                        "--format",
                        "{{title}}|||{{artist}}",
                    ],
                    capture_output=True,
                    text=True,
                    timeout=1,
                )

                title = ""
                artist = ""
                if metadata_result.returncode == 0:
                    parts = metadata_result.stdout.strip().split("|||")
                    title = parts[0] if parts else ""
                    artist = parts[1] if len(parts) > 1 else ""

                players.append(
                    {
                        "player_name": player_name,
                        "status": status,  # "playing", "paused", "stopped"
                        "title": title,
                        "artist": artist,
                        "is_playing": status == "playing",
                    }
                )

            return players

        except Exception as e:
            print(f"⚠ Error getting MPRIS players: {e}")
            return []

    def get_playback_position(self, player_name: Optional[str] = None) -> Optional[float]:
        """
        Get the current playback position in seconds from MPRIS player.
        If player_name is None, uses the first playing player.
        Returns None if position cannot be determined.
        """
        try:
            # If no specific player, find the first playing one
            target_player = player_name
            if target_player is None:
                players = self._get_mpris_players()
                playing = [p for p in players if p.get("is_playing")]
                if not playing:
                    return None
                target_player = playing[0]["player_name"]

            # Get position in seconds
            result = subprocess.run(
                ["playerctl", "-p", target_player, "position"],
                capture_output=True,
                text=True,
                timeout=1,
            )

            if result.returncode == 0:
                # playerctl returns position in seconds (float)
                position = float(result.stdout.strip())
                return position

        except Exception as e:
            print(f"⚠ Error getting playback position: {e}")

        return None

    def get_playback_info(self) -> Optional[Dict[str, Any]]:
        """
        Get comprehensive playback info including position.
        Returns dict with player info and current position.
        """
        try:
            players = self._get_mpris_players()
            playing = [p for p in players if p.get("is_playing")]

            if not playing:
                return None

            player = playing[0]
            player_name = player["player_name"]

            # Get position
            position = self.get_playback_position(player_name)

            # Get duration if available
            duration = None
            try:
                duration_result = subprocess.run(
                    ["playerctl", "-p", player_name, "metadata", "mpris:length"],
                    capture_output=True,
                    text=True,
                    timeout=1,
                )
                if duration_result.returncode == 0:
                    # mpris:length is in microseconds
                    duration = int(duration_result.stdout.strip()) / 1_000_000
            except:
                pass

            return {
                "player_name": player_name,
                "title": player.get("title", ""),
                "artist": player.get("artist", ""),
                "status": player.get("status", ""),
                "position": position,  # in seconds
                "duration": duration,  # in seconds, may be None
                "is_playing": player.get("is_playing", False),
            }

        except Exception as e:
            print(f"⚠ Error getting playback info: {e}")
            return None

    def detect_playing_source(self) -> Optional[Dict[str, Any]]:
        """
        Detects what audio is currently playing on the system.
        PRIORITY: Actively playing sources first, then fall back to others.
        Returns info about the source (browser, spotify, youtube, etc.)
        """
        try:
            # Strategy 1: Use MPRIS (playerctl) for accurate playback state
            mpris_players = self._get_mpris_players()

            # Filter to only playing sources
            playing_sources = [p for p in mpris_players if p.get("is_playing")]

            if playing_sources:
                # Prefer the first actively playing source
                player = playing_sources[0]
                player_name = player["player_name"].lower()

                source_info = {
                    "app_name": player["player_name"],
                    "media_name": player.get("title", ""),
                    "artist": player.get("artist", ""),
                    "type": self._classify_player(player_name, player.get("title", "")),
                    "is_playing": True,
                }

                # Add YouTube-specific detection
                if source_info["type"] == "browser":
                    # Check if it's YouTube based on the title
                    if "youtube" in player.get("title", "").lower():
                        source_info["type"] = "youtube"
                        source_info.update(self._detect_youtube_from_title(player.get("title", "")))

                return source_info

            # Strategy 2: Fall back to pactl if no MPRIS playing sources
            sink_inputs = self._get_all_sink_inputs()

            # Filter to uncorked (actively playing) sources first
            active_sources = [s for s in sink_inputs if not s.get("is_corked", True)]

            if active_sources:
                source = active_sources[0]
            elif sink_inputs:
                # Fall back to any source if none are active
                source = sink_inputs[0]
            else:
                return None

            app_name = source.get("app_name", "")
            media_name = source.get("media_name", "")

            source_info = {
                "app_name": app_name,
                "media_name": media_name,
                "type": self._classify_source(app_name, media_name),
                "is_playing": not source.get("is_corked", True),
            }

            # Try to get more specific info based on the source type
            if "youtube" in media_name.lower():
                source_info["type"] = "youtube"
                source_info.update(self._detect_youtube(app_name, media_name))
            elif "spotify" in app_name.lower():
                source_info.update(self._detect_spotify())
            elif any(x in app_name.lower() for x in ["zoom", "meet", "teams"]):
                source_info["type"] = "meeting"

            return source_info

        except Exception as e:
            print(f"⚠ Error detecting audio source: {e}")
            return None

    def _classify_player(self, player_name: str, title: str) -> str:
        """Classify the type of audio source from MPRIS player."""
        if "spotify" in player_name:
            return "spotify"
        elif any(
            x in player_name
            for x in ["firefox", "chrome", "chromium", "brave", "librewolf", "floorp"]
        ):
            if "youtube" in title.lower():
                return "youtube"
            return "browser"
        elif any(x in player_name for x in ["zoom", "meet", "teams", "slack", "discord"]):
            return "meeting"
        elif any(x in player_name for x in ["vlc", "mpv", "totem", "celluloid"]):
            return "media_player"
        else:
            return "unknown"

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

    def _detect_youtube_from_title(self, title: str) -> Dict[str, Any]:
        """Extract YouTube video info from title."""
        result = {}

        # Clean up the title
        video_title = title
        video_title = re.sub(r"\s*-\s*YouTube\s*$", "", video_title, flags=re.IGNORECASE)
        video_title = re.sub(r"\s*—\s*Mozilla Firefox\s*$", "", video_title, flags=re.IGNORECASE)

        if video_title.strip():
            result["video_title"] = video_title.strip()

        return result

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
            video_title = re.sub(r"\s*-\s*YouTube\s*$", "", video_title, flags=re.IGNORECASE)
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
                title_match = re.search(r'xesam:title.*?string "(.*?)"', output, re.DOTALL)
                artist_match = re.search(r'xesam:artist.*?string "(.*?)"', output, re.DOTALL)

                if title_match:
                    return {
                        "track_title": title_match.group(1),
                        "track_artist": (artist_match.group(1) if artist_match else "Unknown"),
                    }

        except Exception as e:
            print(f"⚠ Could not detect Spotify track: {e}")

        return {}


class AudioDownloader:
    """Downloads full audio from detected sources for transcription."""

    def __init__(self, cache_dir: Path = Path.home() / ".cache" / "omasign" / "audio"):
        self.cache_dir = cache_dir
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.live_only_mode = True  # Default to live-only as requested

    def set_live_only(self, enabled: bool):
        """Set live-only mode (skip ytdlp downloads)."""
        self.live_only_mode = enabled
        print(f"📡 Audio mode: {'Live Only' if enabled else 'Hybrid (ytdlp enabled)'}")

    async def download_audio(self, source_info: Dict[str, Any]) -> Optional[Path]:
        """
        Downloads the full audio file based on the source info.
        Returns path to the downloaded audio file.
        """
        # If live-only mode is enabled, skip all downloads
        if self.live_only_mode:
            print("📡 Live-only mode: Skipping audio download, using live transcription")
            return None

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
            result = await loop.run_in_executor(None, self._run_ytdlp, search_query, output_file)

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
