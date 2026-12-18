from __future__ import annotations

import difflib
import json
import os
import re
import subprocess
import urllib.parse
import webbrowser
from pathlib import Path
from typing import Callable, Iterable


BLOCKED_FILE_EXTENSIONS = {
    ".exe", ".com", ".scr", ".msi", ".msp", ".bat", ".cmd", ".ps1",
    ".psm1", ".vbs", ".vbe", ".js", ".jse", ".wsf", ".wsh", ".hta",
    ".reg", ".lnk", ".url", ".dll", ".sys", ".ocx", ".jar", ".py",
    ".pyw", ".sh", ".bash", ".appx", ".msix",
}

BUILTIN_APPS = {
    "notepad": ("notepad.exe", ("notepad", "notepad exe", "نوت پد", "نوت‌پد", "دفترچه یادداشت")),
    "calculator": ("calc.exe", ("calculator", "calc", "ماشین حساب", "ماشین‌حساب", "حسابگر")),
    "paint": ("mspaint.exe", ("paint", "mspaint", "نقاشی", "برنامه نقاشی")),
    "explorer": ("explorer.exe", ("explorer", "file explorer", "فایل اکسپلورر", "اکسپلورر")),
    "task_manager": ("taskmgr.exe", ("task manager", "taskmgr", "مدیریت وظایف", "تسک منیجر")),
    "control_panel": ("control.exe", ("control panel", "کنترل پنل")),
}

TARGET_ALIASES = {
    "gta 5": ("gta v", "grand theft auto v"),
    "gta v": ("gta 5", "grand theft auto v"),
    "grand theft auto 5": ("gta v", "grand theft auto v"),
    "rdr2": ("red dead redemption 2", "red dead 2"),
    "red dead 2": ("red dead redemption 2", "rdr2"),
    "fifa 23": ("ea sports fifa 23",),
    "fc 24": ("ea sports fc 24", "fifa 24"),
}

SKIP_DIRS = {
    "appdata", "windows", "program files", "program files (x86)",
    "$recycle.bin", "system volume information", "node_modules",
    ".git", ".cache", "temp", "tmp",
}

MAX_SHORTCUTS = 5000
MAX_FILES = 3500
MAX_FILE_DEPTH = 3


def normalize_name(value: str) -> str:
    translations = str.maketrans({
        "ي": "ی", "ك": "ک", "ۀ": "ه", "ة": "ه",
        "أ": "ا", "إ": "ا", "ؤ": "و",
    })
    text = str(value).translate(translations).casefold().strip()
    text = re.sub(r"\.(lnk|exe|url|appref-ms)$", "", text)
    text = re.sub(r"[^\w]+", " ", text, flags=re.UNICODE)
    return " ".join(text.split())


def extract_open_target(command: str) -> str | None:
    """Extract a target from Persian or English open/launch/play requests."""
    text = " ".join(str(command).strip().split())
    if not text:
        return None

    text = text.translate(str.maketrans({"ي": "ی", "ك": "ک", "ۀ": "ه", "ة": "ه"}))
    lower = text.casefold()

    english_prefixes = ("please open ", "open ", "launch ", "run ", "play ")
    for prefix in english_prefixes:
        if lower.startswith(prefix):
            text = text[len(prefix):].strip()
            break
    else:
        persian_endings = (
            " رو باز کن", " را باز کن", " بازش کن", " باز کن",
            " رو اجرا کن", " را اجرا کن", " اجرا کن",
            " رو بالا بیار", " را بالا بیار", " بالا بیار",
            " رو باز کنی", " را باز کنی", " باز کنی",
        )
        extracted = False
        for ending in persian_endings:
            if lower.endswith(ending):
                text = text[:-len(ending)].strip()
                extracted = True
                break

        if not extracted:
            persian_prefixes = ("باز کن ", "اجرا کن ", "بالا بیار ")
            for prefix in persian_prefixes:
                if lower.startswith(prefix):
                    text = text[len(prefix):].strip()
                    extracted = True
                    break
        if not extracted:
            return None

    # Remove polite lead-ins and object-type labels.
    text = re.sub(r"^(لطفاً?|میشه|می‌شه|میخوام|می‌خوام|برام|جارویس)\s+", "", text, flags=re.IGNORECASE)
    text = re.sub(r"^(my\s+)?(game|app|application|file)\s+", "", text, flags=re.IGNORECASE)
    text = re.sub(r"^(برنامه|اپلیکیشن|اپ|بازی|فایل|فایلی)\s+", "", text)
    text = re.sub(r"^(این|اون|یه|یک)\s+", "", text)
    text = re.sub(r"^(به نام|با نام)\s+", "", text)
    text = text.strip().strip("\"'“”‘’")
    text = re.sub(r"\s+(رو|را)$", "", text).strip()
    return text or None


def is_safe_user_file(path: str | Path) -> bool:
    try:
        candidate = Path(path).expanduser().resolve(strict=True)
        return candidate.is_file() and candidate.suffix.casefold() not in BLOCKED_FILE_EXTENSIONS
    except (OSError, RuntimeError, ValueError):
        return False


def open_user_file(path: str | Path, opener: Callable[[str], object] | None = None) -> tuple[bool, str]:
    """Open a user-selected document with its Windows default application, never execute scripts."""
    candidate = Path(path).expanduser()
    if not is_safe_user_file(candidate):
        return False, "این فایل اجرایی یا اسکریپت است و JARVIS برای امنیت آن را اجرا نمی‌کند."

    try:
        resolved = str(candidate.resolve(strict=True))
        launch = opener or getattr(os, "startfile", None)
        if launch is None:
            return False, "بازکردن فایل با برنامه پیش‌فرض فقط روی ویندوز پشتیبانی می‌شود."
        launch(resolved)
        return True, f"فایل «{candidate.name}» با برنامه پیش‌فرض ویندوز باز شد."
    except OSError:
        return False, "ویندوز نتوانست برنامه پیش‌فرض این فایل را باز کند."


def _name_score(query: str, candidate: str) -> float:
    q = normalize_name(query)
    c = normalize_name(candidate)
    if not q or not c:
        return 0.0
    if q == c:
        return 1.0
    if q in c:
        return min(0.97, 0.82 + 0.15 * len(q) / max(len(c), 1))
    if c in q and len(c) >= 3:
        return min(0.90, 0.74 + 0.16 * len(c) / max(len(q), 1))

    q_tokens, c_tokens = set(q.split()), set(c.split())
    token_score = len(q_tokens & c_tokens) / max(len(q_tokens | c_tokens), 1)
    sequence_score = difflib.SequenceMatcher(None, q, c, autojunk=False).ratio()
    return 0.72 * sequence_score + 0.28 * token_score


class WindowsLauncher:
    """Finds installed apps/games and user documents without arbitrary shell execution."""

    def __init__(
        self,
        start_file: Callable[[str], object] | None = None,
        popen: Callable[..., object] | None = None,
        extra_search_roots: Callable[[], Iterable[str | Path]] | None = None,
    ) -> None:
        self._start_file = start_file or getattr(os, "startfile", None)
        self._popen = popen or subprocess.Popen
        self._extra_search_roots = extra_search_roots or (lambda: [])

    def handle_request(self, raw_command: str) -> tuple[bool, str]:
        target = extract_open_target(raw_command)
        if not target:
            return False, ""
        return True, self.open_target(target)

    def open_target(self, target: str) -> str:
        target = target.strip().strip("\"'“”‘’")
        if not target:
            return "اسم برنامه، بازی یا فایل را نگرفتم."

        # Explicit paths are allowed only for non-executable user files.
        explicit = Path(target).expanduser()
        if explicit.exists() and explicit.is_file():
            ok, message = open_user_file(explicit, self._start_file)
            return message

        normalized = normalize_name(target)
        if normalized in {"google", "گوگل"}:
            webbrowser.open("https://www.google.com")
            return "گوگل را در مرورگر پیش‌فرض باز کردم."
        if normalized in {"youtube", "یوتیوب"}:
            webbrowser.open("https://www.youtube.com")
            return "یوتیوب را در مرورگر پیش‌فرض باز کردم."
        if normalized in {"browser", "مرورگر", "مرورگر اینترنت"}:
            webbrowser.open("about:blank")
            return "مرورگر پیش‌فرض را باز کردم."

        builtin = self._find_builtin(normalized)
        if builtin:
            display_name, executable = builtin
            try:
                self._popen([executable], shell=False, close_fds=True)
                return f"برنامه «{display_name}» را اجرا کردم."
            except (OSError, FileNotFoundError):
                return f"نتوانستم «{display_name}» را اجرا کنم؛ ممکن است روی این ویندوز موجود نباشد."

        candidates = self._installed_app_candidates()
        matches = self._rank_candidates(target, candidates)
        if matches:
            chosen, score = matches[0]
            if score >= 0.76:
                if len(matches) > 1 and score - matches[1][1] < 0.025:
                    options = "، ".join(item[0]["name"] for item in matches[:3])
                    return f"چند مورد شبیه پیدا کردم: {options}. نام دقیق برنامه یا بازی را بگو."
                return self._launch_candidate(chosen)

        file_matches = self._find_user_files(target)
        if file_matches:
            chosen, score = file_matches[0]
            if score >= 0.78:
                if len(file_matches) > 1 and score - file_matches[1][1] < 0.025:
                    options = "، ".join(p.name for p, _ in file_matches[:3])
                    return f"چند فایل با نام مشابه پیدا کردم: {options}. نام دقیق فایل را بگو."
                ok, message = open_user_file(chosen, self._start_file)
                return message

        return (
            f"«{target}» را پیدا نکردم. میان‌بر برنامه را به Start Menu یا Desktop اضافه کن، "
            "یا نام دقیق فایل را همراه پسوندش بگو."
        )

    def _find_builtin(self, normalized: str) -> tuple[str, str] | None:
        for display_name, (executable, aliases) in BUILTIN_APPS.items():
            for alias in aliases:
                if normalize_name(alias) == normalized:
                    return display_name.replace("_", " ").title(), executable
        return None

    def _user_shortcut_roots(self) -> list[Path]:
        roots: list[Path] = []
        appdata = os.environ.get("APPDATA")
        programdata = os.environ.get("PROGRAMDATA")
        userprofile = os.environ.get("USERPROFILE")
        public = os.environ.get("PUBLIC")

        if appdata:
            roots.append(Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs")
        if programdata:
            roots.append(Path(programdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs")
        if userprofile:
            roots.append(Path(userprofile) / "Desktop")
        if public:
            roots.append(Path(public) / "Desktop")

        return self._unique_existing_dirs(roots)

    @staticmethod
    def _unique_existing_dirs(roots: Iterable[str | Path]) -> list[Path]:
        result: list[Path] = []
        seen: set[str] = set()
        for root in roots:
            try:
                path = Path(root).expanduser().resolve()
            except (OSError, RuntimeError):
                continue
            key = str(path).casefold()
            if key not in seen and path.is_dir():
                seen.add(key)
                result.append(path)
        return result

    def _shortcut_candidates(self) -> list[dict[str, str]]:
        found: list[dict[str, str]] = []
        for root in self._user_shortcut_roots():
            for current, dirs, files in os.walk(root, topdown=True, followlinks=False):
                dirs[:] = [d for d in dirs if not d.startswith(".")]
                for filename in files:
                    if not filename.casefold().endswith(".lnk"):
                        continue
                    path = Path(current) / filename
                    found.append({
                        "name": path.stem,
                        "kind": "shortcut",
                        "value": str(path),
                    })
                    if len(found) >= MAX_SHORTCUTS:
                        return found
        return found

    def _steam_roots(self) -> list[Path]:
        roots: list[Path] = []
        for env_key in ("PROGRAMFILES(X86)", "PROGRAMFILES", "LOCALAPPDATA"):
            value = os.environ.get(env_key)
            if value:
                roots.append(Path(value) / "Steam")

        if os.name == "nt":
            try:
                import winreg
                for hive, subkey in (
                    (winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam"),
                    (winreg.HKEY_LOCAL_MACHINE, r"Software\WOW6432Node\Valve\Steam"),
                ):
                    try:
                        with winreg.OpenKey(hive, subkey) as key:
                            value, _ = winreg.QueryValueEx(key, "SteamPath")
                            roots.append(Path(value))
                    except OSError:
                        continue
            except ImportError:
                pass

        return self._unique_existing_dirs(roots)

    def _steam_candidates(self) -> list[dict[str, str]]:
        candidates: list[dict[str, str]] = []
        libraries: list[Path] = []
        for steam_root in self._steam_roots():
            libraries.append(steam_root / "steamapps")
            library_file = steam_root / "steamapps" / "libraryfolders.vdf"
            try:
                content = library_file.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for raw_path in re.findall(r'"path"\s*"([^"]+)"', content, flags=re.IGNORECASE):
                libraries.append(Path(raw_path.replace("\\\\", "\\")) / "steamapps")

        for library in self._unique_existing_dirs(libraries):
            try:
                manifests = list(library.glob("appmanifest_*.acf"))
            except OSError:
                continue
            for manifest in manifests:
                try:
                    content = manifest.read_text(encoding="utf-8", errors="replace")
                    app_id = re.search(r'"appid"\s*"(\d+)"', content, re.IGNORECASE)
                    name = re.search(r'"name"\s*"([^"]+)"', content, re.IGNORECASE)
                    if app_id and name:
                        candidates.append({
                            "name": name.group(1),
                            "kind": "steam",
                            "value": f"steam://rungameid/{app_id.group(1)}",
                        })
                except OSError:
                    continue
        return candidates

    def _epic_candidates(self) -> list[dict[str, str]]:
        program_data = os.environ.get("PROGRAMDATA")
        if not program_data:
            return []
        manifests = Path(program_data) / "Epic" / "EpicGamesLauncher" / "Data" / "Manifests"
        if not manifests.is_dir():
            return []

        candidates: list[dict[str, str]] = []
        try:
            for manifest in manifests.glob("*.item"):
                try:
                    data = json.loads(manifest.read_text(encoding="utf-8"))
                    name = str(data.get("DisplayName") or "").strip()
                    app_name = str(data.get("AppName") or "").strip()
                    if name and app_name:
                        uri = (
                            "com.epicgames.launcher://apps/"
                            + urllib.parse.quote(app_name, safe="")
                            + "?action=launch&silent=true"
                        )
                        candidates.append({"name": name, "kind": "epic", "value": uri})
                except (OSError, json.JSONDecodeError):
                    continue
        except OSError:
            pass
        return candidates

    def _installed_app_candidates(self) -> list[dict[str, str]]:
        candidates = self._shortcut_candidates() + self._steam_candidates() + self._epic_candidates()
        # Prefer Start Menu shortcuts if the same game is also present in a launcher manifest.
        unique: dict[str, dict[str, str]] = {}
        for candidate in candidates:
            key = normalize_name(candidate["name"])
            if key and key not in unique:
                unique[key] = candidate
        return list(unique.values())

    @staticmethod
    def _query_variants(target: str) -> list[str]:
        variants = [target]
        base = normalize_name(target)
        for key, aliases in TARGET_ALIASES.items():
            if base == normalize_name(key):
                variants.extend(aliases)
        return variants

    def _rank_candidates(
        self,
        target: str,
        candidates: list[dict[str, str]],
    ) -> list[tuple[dict[str, str], float]]:
        variants = self._query_variants(target)
        ranked: list[tuple[dict[str, str], float]] = []
        for candidate in candidates:
            score = max(_name_score(variant, candidate["name"]) for variant in variants)
            ranked.append((candidate, score))
        ranked.sort(key=lambda item: item[1], reverse=True)
        return ranked

    def _launch_candidate(self, candidate: dict[str, str]) -> str:
        kind = candidate["kind"]
        value = candidate["value"]
        try:
            if kind == "shortcut":
                if self._start_file is None:
                    return "بازکردن میان‌بر فقط روی ویندوز پشتیبانی می‌شود."
                self._start_file(value)
            elif kind in {"steam", "epic"}:
                if self._start_file is None:
                    return "اجرای بازی از لانچر فقط روی ویندوز پشتیبانی می‌شود."
                self._start_file(value)
            else:
                return "نوع برنامه برای اجرا مجاز نیست."
            return f"«{candidate['name']}» را از میان‌بر نصب‌شده باز کردم."
        except OSError:
            return f"میان‌بر «{candidate['name']}» پیدا شد، اما ویندوز نتوانست آن را اجرا کند."

    def _file_search_roots(self) -> list[Path]:
        home = Path.home()
        roots = [
            home / "Desktop",
            home / "Documents",
            home / "Downloads",
            home / "Pictures",
            home / "Videos",
            home / "Music",
        ]
        try:
            roots.extend(self._extra_search_roots() or [])
        except Exception:
            pass
        return self._unique_existing_dirs(roots)

    def _find_user_files(self, target: str) -> list[tuple[Path, float]]:
        target_name = Path(target).name
        query = Path(target_name).stem if Path(target_name).suffix else target_name
        ranked: list[tuple[Path, float]] = []
        scanned = 0

        for root in self._file_search_roots():
            root_depth = len(root.parts)
            for current, dirs, files in os.walk(root, topdown=True, followlinks=False):
                current_path = Path(current)
                depth = len(current_path.parts) - root_depth
                if depth >= MAX_FILE_DEPTH:
                    dirs[:] = []
                else:
                    dirs[:] = [
                        name for name in dirs
                        if name.casefold() not in SKIP_DIRS and not name.startswith(".")
                    ]

                for filename in files:
                    scanned += 1
                    if scanned > MAX_FILES:
                        ranked.sort(key=lambda item: item[1], reverse=True)
                        return ranked[:5]
                    path = current_path / filename
                    if path.suffix.casefold() in BLOCKED_FILE_EXTENSIONS:
                        continue
                    score = max(
                        _name_score(query, path.stem),
                        _name_score(target_name, path.name),
                    )
                    if score >= 0.55:
                        ranked.append((path, score))

        ranked.sort(key=lambda item: item[1], reverse=True)
        return ranked[:5]
