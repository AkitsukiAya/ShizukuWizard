"""Optional online Japanese event-name catalog with local cache in ``work/``.

Fetches public community event/episode titles (``events.json`` and
``eventStories.json``) at runtime and caches a compact index under the
git-ignored ``work/event_catalog_cache.json`` so zero game data is bundled in
the repository.  Network failures are always swallowed gracefully and fall back
to pure local OCR.
"""

from __future__ import annotations

import difflib
import json
import re
import threading
import time
import unicodedata
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

CATALOG_CACHE_FILENAME = "event_catalog_cache.json"
CACHE_TTL_SECONDS = 24 * 3600

EVENTS_URLS = (
    # Primary: same Japanese master-data source used by pjsk.moe (Moesekai)
    "https://metadata.exmeaning.com/jp/master/events.json",
    # Fallbacks: CN-friendly CDN mirrors and community GitHub Pages/raw
    "https://cdn.jsdelivr.net/gh/Sekai-World/sekai-master-db-diff@main/events.json",
    "https://fastly.jsdelivr.net/gh/Sekai-World/sekai-master-db-diff@main/events.json",
    "https://gcore.jsdelivr.net/gh/Sekai-World/sekai-master-db-diff@main/events.json",
    "https://sekai-world.github.io/sekai-master-db-diff/events.json",
    "https://raw.githubusercontent.com/Sekai-World/sekai-master-db-diff/main/events.json",
)
EVENT_STORIES_URLS = (
    "https://metadata.exmeaning.com/jp/master/eventStories.json",
    "https://cdn.jsdelivr.net/gh/Sekai-World/sekai-master-db-diff@main/eventStories.json",
    "https://fastly.jsdelivr.net/gh/Sekai-World/sekai-master-db-diff@main/eventStories.json",
    "https://gcore.jsdelivr.net/gh/Sekai-World/sekai-master-db-diff@main/eventStories.json",
    "https://sekai-world.github.io/sekai-master-db-diff/eventStories.json",
    "https://raw.githubusercontent.com/Sekai-World/sekai-master-db-diff/main/eventStories.json",
)
UNIT_STORIES_URLS = (
    "https://metadata.exmeaning.com/jp/master/unitStories.json",
    "https://cdn.jsdelivr.net/gh/Sekai-World/sekai-master-db-diff@main/unitStories.json",
    "https://fastly.jsdelivr.net/gh/Sekai-World/sekai-master-db-diff@main/unitStories.json",
    "https://gcore.jsdelivr.net/gh/Sekai-World/sekai-master-db-diff@main/unitStories.json",
    "https://sekai-world.github.io/sekai-master-db-diff/unitStories.json",
    "https://raw.githubusercontent.com/Sekai-World/sekai-master-db-diff/main/unitStories.json",
)
_UNIT_MAIN_STORY_NAMES: dict[str, tuple[int, str]] = {
    "light_sound": (-1, "Leo/need メインストーリー"),
    "idol": (-2, "MORE MORE JUMP! メインストーリー"),
    "street": (-3, "Vivid BAD SQUAD メインストーリー"),
    "theme_park": (-4, "ワンダーランズ×ショウタイム メインストーリー"),
    "school_refusal": (-5, "25時、ナイトコードで。 メインストーリー"),
}
_PIAPRO_SEKAI_STORY_NAMES: dict[str, tuple[int, str]] = {
    "vsleo_": (-6, "VIRTUAL SINGER 教室のセカイ編"),
    "vsmmj_": (-7, "VIRTUAL SINGER ステージのセカイ編"),
    "vsstreet_": (-8, "VIRTUAL SINGER ストリートのセカイ編"),
    "vswonder_": (-9, "VIRTUAL SINGER ワンダーランドのセカイ編"),
    "vsnightcode_": (-10, "VIRTUAL SINGER 誰もいないセカイ編"),
}
# Public CORS-* scenario CDN provided by Moesekai (https://pjsk.moe):
# Cloudflare main line + EdgeOne backup line (CN-friendly).
SCENARIO_DOMAINS = (
    "https://storage.pjsk.moe",
    "https://storage.exmeaning.com",
)
SCENARIO_CACHE_DIRNAME = "scenario_cache"


def _norm(text: str) -> str:
    nfkc = unicodedata.normalize("NFKC", text or "").lower()
    return "".join(ch for ch in nfkc if ch.isalnum())


def _fetch_json(
    urls: tuple[str, ...],
    *,
    timeout: float = 6.0,
    total_budget: float = 20.0,
) -> Any | None:
    """Fetch JSON from ordered mirrors (Moesekai primary first) within a strict time budget."""
    deadline = time.monotonic() + max(timeout, total_budget)
    for url in urls:
        remaining = deadline - time.monotonic()
        if remaining <= 0.5:
            break
        req_timeout = min(timeout, remaining)
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "ShizukuWizard/0.1"})
            with urllib.request.urlopen(req, timeout=req_timeout) as resp:
                chunks: list[bytes] = []
                timed_out = False
                while True:
                    if time.monotonic() > deadline:
                        timed_out = True
                        break
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    chunks.append(chunk)
                if timed_out:
                    continue
                raw = b"".join(chunks).decode("utf-8", errors="replace")
            return json.loads(raw)
        except (urllib.error.URLError, TimeoutError, OSError, ValueError):
            continue
    return None


@dataclass(slots=True)
class EventCatalogEntry:
    event_id: int
    name: str
    episode_titles: list[str]
    assetbundle_name: str = ""
    scenario_ids: list[str] = None  # type: ignore[assignment]
    opening_title: str = ""

    def __post_init__(self) -> None:
        if self.scenario_ids is None:
            self.scenario_ids = []


class EventCatalog:
    """Resolve noisy OCR logo/chapter strings to exact official Japanese event names."""

    def __init__(self, entries: list[EventCatalogEntry] | None = None) -> None:
        self.entries: list[EventCatalogEntry] = entries or []
        self._refresh_lock = threading.Lock()
        self._refresh_thread: threading.Thread | None = None
        self._refresh_started: bool = False

    @staticmethod
    def _save_cache(work_dir: Path, entries: list[EventCatalogEntry]) -> None:
        try:
            work_dir.mkdir(parents=True, exist_ok=True)
            cache_path = work_dir / CATALOG_CACHE_FILENAME
            data = {
                "fetched_at": time.time(),
                "entries": [
                    {
                        "id": e.event_id,
                        "name": e.name,
                        "episodes": e.episode_titles,
                        "assetbundle": e.assetbundle_name,
                        "scenarios": e.scenario_ids,
                        **({"opening": e.opening_title} if e.opening_title else {}),
                    }
                    for e in entries
                ],
            }
            tmp = cache_path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            tmp.replace(cache_path)
        except OSError:
            pass

    def start_background_refresh(self, work_dir: Path) -> bool:
        """Start a daemon thread to refresh the catalog from Moesekai/mirrors without blocking."""
        with self._refresh_lock:
            if self._refresh_started:
                return False
            self._refresh_started = True

            def _worker() -> None:
                try:
                    fresh = self._fetch_from_network()
                    if fresh:
                        self.entries = fresh
                        self._save_cache(work_dir, fresh)
                except Exception:  # noqa: BLE001 - background catalog refresh is strictly best-effort
                    pass

            thread = threading.Thread(target=_worker, name="sw-catalog-refresh", daemon=True)
            self._refresh_thread = thread
            thread.start()
            return True

    @classmethod
    def load_or_fetch(
        cls,
        work_dir: Path,
        *,
        ttl_seconds: float = CACHE_TTL_SECONDS,
        allow_network: bool = True,
        async_refresh: bool = False,
    ) -> EventCatalog:
        cache_path = work_dir / CATALOG_CACHE_FILENAME
        cached_entries: list[EventCatalogEntry] = []
        cache_fresh = False
        if cache_path.is_file():
            try:
                payload = json.loads(cache_path.read_text(encoding="utf-8"))
                fetched_at = float(payload.get("fetched_at", 0.0))
                raw_entries = payload.get("entries") or []
                for item in raw_entries:
                    if isinstance(item, dict) and item.get("name"):
                        cached_entries.append(
                            EventCatalogEntry(
                                event_id=int(item.get("id", 0)),
                                name=str(item["name"]),
                                episode_titles=[str(t) for t in (item.get("episodes") or []) if t],
                                assetbundle_name=str(item.get("assetbundle") or ""),
                                scenario_ids=[str(s) for s in (item.get("scenarios") or []) if s],
                                opening_title=str(item.get("opening") or ""),
                            )
                        )
                has_scenario_meta = any(e.assetbundle_name and e.scenario_ids for e in cached_entries)
                has_unit_stories = any(e.event_id < 0 and e.assetbundle_name for e in cached_entries)
                if (
                    cached_entries
                    and has_scenario_meta
                    and has_unit_stories
                    and (time.time() - fetched_at) < ttl_seconds
                ):
                    cache_fresh = True
            except (OSError, ValueError, TypeError):
                cached_entries = []

        if cache_fresh or not allow_network:
            return cls(cached_entries)

        if async_refresh:
            catalog = cls(cached_entries)
            catalog.start_background_refresh(work_dir)
            return catalog

        fresh = cls._fetch_from_network()
        if fresh:
            cls._save_cache(work_dir, fresh)
            return cls(fresh)

        return cls(cached_entries)

    @staticmethod
    def _fetch_from_network() -> list[EventCatalogEntry]:
        events_raw = _fetch_json(EVENTS_URLS)
        if not isinstance(events_raw, list):
            return []
        stories_raw = _fetch_json(EVENT_STORIES_URLS)
        episodes_by_event: dict[int, tuple[str, list[str], list[str]]] = {}
        if isinstance(stories_raw, list):
            for story in stories_raw:
                if not isinstance(story, dict):
                    continue
                ev_id = story.get("eventId")
                ab = str(story.get("assetbundleName") or "").strip()
                eps = story.get("eventStoryEpisodes")
                if isinstance(ev_id, int) and isinstance(eps, list):
                    valid_eps = [ep for ep in eps if isinstance(ep, dict)]
                    valid_eps.sort(
                        key=lambda ep: ep.get("episodeNo")
                        if isinstance(ep.get("episodeNo"), int)
                        else 9999
                    )
                    titles: list[str] = []
                    sc_ids: list[str] = []
                    for ep in valid_eps:
                        ep_title = str(ep.get("title") or "").strip()
                        sc_id = str(ep.get("scenarioId") or "").strip()
                        if not ep_title and not sc_id:
                            continue
                        titles.append(ep_title)
                        sc_ids.append(sc_id)
                    episodes_by_event[ev_id] = (ab, titles, sc_ids)

        entries: list[EventCatalogEntry] = []
        for ev in events_raw:
            if not isinstance(ev, dict):
                continue
            ev_id = ev.get("id")
            name = str(ev.get("name") or "").strip()
            if isinstance(ev_id, int) and name:
                ab, ep_titles, sc_ids = episodes_by_event.get(ev_id, ("", [], []))
                entries.append(
                    EventCatalogEntry(
                        event_id=ev_id,
                        name=name,
                        episode_titles=ep_titles,
                        assetbundle_name=ab,
                        scenario_ids=sc_ids,
                    )
                )
        unit_stories_raw = _fetch_json(UNIT_STORIES_URLS)
        if isinstance(unit_stories_raw, list):
            entries.extend(EventCatalog._parse_unit_stories(unit_stories_raw))
        return entries

    @staticmethod
    def _parse_unit_stories(unit_stories_raw: list[Any]) -> list[EventCatalogEntry]:
        """Parse ``unitStories.json`` into canonical main-story & VIRTUAL SINGER world entries."""
        parsed: list[EventCatalogEntry] = []
        for unit_obj in unit_stories_raw:
            if not isinstance(unit_obj, dict):
                continue
            unit_key = str(unit_obj.get("unit") or "").strip()
            chapters = unit_obj.get("chapters")
            if not isinstance(chapters, list) or not chapters:
                continue
            chapter_assetbundle = ""
            all_eps: list[dict[str, Any]] = []
            for ch in chapters:
                if isinstance(ch, dict):
                    ab = str(ch.get("assetbundleName") or "").strip()
                    if ab and not chapter_assetbundle:
                        chapter_assetbundle = ab
                    if isinstance(ch.get("episodes"), list):
                        all_eps.extend(ep for ep in ch["episodes"] if isinstance(ep, dict))
            all_eps.sort(
                key=lambda ep: ep.get("episodeNo") if isinstance(ep.get("episodeNo"), int) else 9999
            )
            if unit_key in _UNIT_MAIN_STORY_NAMES:
                ev_id, canonical_name = _UNIT_MAIN_STORY_NAMES[unit_key]
                opening = ""
                ep_titles: list[str] = []
                sc_ids: list[str] = []
                for ep in all_eps:
                    title = str(ep.get("title") or "").strip()
                    sc_id = str(ep.get("scenarioId") or "").strip()
                    if sc_id.endswith("_00") or (not opening and title == "オープニング"):
                        opening = title or "オープニング"
                        continue
                    if title or sc_id:
                        ep_titles.append(title)
                        sc_ids.append(sc_id)
                if ep_titles:
                    parsed.append(
                        EventCatalogEntry(
                            event_id=ev_id,
                            name=canonical_name,
                            episode_titles=ep_titles,
                            assetbundle_name=chapter_assetbundle,
                            scenario_ids=sc_ids,
                            opening_title=opening,
                        )
                    )
            elif unit_key == "piapro":
                grouped: dict[str, tuple[list[str], list[str]]] = {}
                for ep in all_eps:
                    title = str(ep.get("title") or "").strip()
                    sc_id = str(ep.get("scenarioId") or "").strip()
                    for prefix in _PIAPRO_SEKAI_STORY_NAMES:
                        if sc_id.startswith(prefix):
                            t_list, s_list = grouped.setdefault(prefix, ([], []))
                            t_list.append(title)
                            s_list.append(sc_id)
                            break
                for prefix, (ev_id, canonical_name) in _PIAPRO_SEKAI_STORY_NAMES.items():
                    if prefix in grouped and grouped[prefix][0]:
                        parsed.append(
                            EventCatalogEntry(
                                event_id=ev_id,
                                name=canonical_name,
                                episode_titles=grouped[prefix][0],
                                assetbundle_name=chapter_assetbundle,
                                scenario_ids=grouped[prefix][1],
                            )
                        )
        return parsed

    def _match_by_logo(self, logo_hint: str, pool: list[EventCatalogEntry]) -> str | None:
        cleaned_logo = re.sub(r"world\s*link", " ", logo_hint, flags=re.IGNORECASE).strip()
        norm_logo = _norm(cleaned_logo)
        if len(norm_logo) < 3 or not pool:
            return None
        logo_tokens = [tok for tok in (_norm(w) for w in cleaned_logo.split()) if len(tok) >= 2]
        scored: list[tuple[float, EventCatalogEntry]] = []
        for entry in pool:
            if not entry.episode_titles:
                continue
            norm_name = _norm(entry.name)
            if not norm_name:
                continue
            if norm_logo == norm_name:
                return entry.name
            seq_ratio = difflib.SequenceMatcher(None, norm_logo, norm_name).ratio()
            token_bonus = 0.0
            if logo_tokens:
                matched_tokens = sum(1 for tok in logo_tokens if tok in norm_name)
                token_bonus = 0.25 * (matched_tokens / len(logo_tokens))
            scored.append((seq_ratio + token_bonus, entry))
        if not scored:
            return None
        scored.sort(key=lambda item: item[0], reverse=True)
        best_score, best_entry = scored[0]
        second_score = scored[1][0] if len(scored) > 1 else 0.0
        if best_score >= 0.72 and (len(scored) == 1 or best_score - second_score >= 0.08):
            return best_entry.name
        return None

    @staticmethod
    def _entry_matches_chapter_subtitle(
        entry: EventCatalogEntry,
        sub_norm: str,
        chapter_number: int | None = None,
    ) -> bool:
        if not entry.episode_titles or len(sub_norm) < 2:
            return False
        min_ratio = 0.99 if len(sub_norm) <= 2 else 0.80
        # When chapter_number is known (e.g. 第1話 -> index 0), check that exact slot first.
        if chapter_number is not None and 1 <= chapter_number <= len(entry.episode_titles):
            slot_norm = _norm(entry.episode_titles[chapter_number - 1])
            if slot_norm and difflib.SequenceMatcher(None, sub_norm, slot_norm).ratio() >= min_ratio:
                return True
            return False
        return any(
            difflib.SequenceMatcher(None, sub_norm, _norm(ep)).ratio() >= min_ratio
            for ep in entry.episode_titles
            if ep
        )

    def _narrow_candidates_by_chapters(
        self,
        *,
        chapter_subtitles: list[str] | None = None,
        chapter_subtitles_by_number: dict[int, str] | None = None,
    ) -> list[EventCatalogEntry]:
        """Progressively filter candidate events chapter-by-chapter until unique or exhausted."""
        probes: list[tuple[int | None, str]] = []
        if chapter_subtitles_by_number:
            for ch_no in sorted(chapter_subtitles_by_number):
                s = _norm(chapter_subtitles_by_number[ch_no])
                if len(s) >= 2:
                    probes.append((ch_no, s))
        if not probes and chapter_subtitles:
            for raw in chapter_subtitles:
                s = _norm(raw)
                if len(s) >= 2:
                    probes.append((None, s))
        if not probes:
            return []

        candidates = [e for e in self.entries if e.episode_titles]
        matched_any = False
        for ch_no, sub_norm in probes:
            narrowed = [
                e for e in candidates if self._entry_matches_chapter_subtitle(e, sub_norm, chapter_number=ch_no)
            ]
            # Fallback to any-slot match if exact chapter-number slot had 0 hits (e.g. World Link offset)
            if not narrowed and ch_no is not None:
                narrowed = [
                    e for e in candidates if self._entry_matches_chapter_subtitle(e, sub_norm, chapter_number=None)
                ]
            if narrowed:
                candidates = narrowed
                matched_any = True
                if len(candidates) == 1:
                    return candidates
        return candidates if matched_any else []

    def resolve_title(
        self,
        *,
        logo_hint: str = "",
        chapter_subtitles: list[str] | None = None,
        chapter_subtitles_by_number: dict[int, str] | None = None,
    ) -> str | None:
        """Uniquely identify an event: Logo OCR first -> progressive chapter-by-chapter narrowing."""
        if not self.entries:
            return None

        # 1) Try unique identification from the event artwork logo first.
        by_logo = self._match_by_logo(logo_hint, self.entries)
        if by_logo is not None:
            return by_logo

        # 2) Progressively narrow by visible chapter subtitles (第1話, 第2話, ...) until unique.
        candidates = self._narrow_candidates_by_chapters(
            chapter_subtitles=chapter_subtitles,
            chapter_subtitles_by_number=chapter_subtitles_by_number,
        )
        if len(candidates) == 1:
            return candidates[0].name
        if len(candidates) >= 2 and logo_hint:
            # Weak logo hint can still break a tie among already-narrowed chapter candidates.
            tiebreak = self._match_by_logo(logo_hint, candidates)
            if tiebreak is not None:
                return tiebreak

        return None

    def find_candidate_events(
        self,
        *,
        logo_hint: str = "",
        chapter_subtitles: list[str] | None = None,
        chapter_subtitles_by_number: dict[int, str] | None = None,
        max_candidates: int = 8,
    ) -> list[str]:
        """Return narrowed candidate event names when all visible chapters still leave >=2 matches."""
        if not self.entries:
            return []
        candidates = self._narrow_candidates_by_chapters(
            chapter_subtitles=chapter_subtitles,
            chapter_subtitles_by_number=chapter_subtitles_by_number,
        )
        if not candidates:
            return []
        cleaned_logo = re.sub(r"world\s*link", " ", logo_hint, flags=re.IGNORECASE).strip()
        norm_logo = _norm(cleaned_logo)
        if len(norm_logo) >= 2:
            candidates.sort(
                key=lambda e: difflib.SequenceMatcher(None, norm_logo, _norm(e.name)).ratio(),
                reverse=True,
            )
        return [e.name for e in candidates[: max(1, max_candidates)]]

    def _find_entry_by_name(self, event_name: str) -> EventCatalogEntry | None:
        target = _norm(event_name)
        if not target:
            return None
        for entry in self.entries:
            if _norm(entry.name) == target:
                return entry
        return None

    def get_episode_title(self, event_name: str, chapter_number: int) -> str | None:
        """Return the official Japanese title for 1-based ``chapter_number`` (or 0 for opening)."""
        if chapter_number < 0:
            return None
        entry = self._find_entry_by_name(event_name)
        if entry is None:
            return None
        if chapter_number == 0:
            return entry.opening_title or None
        if chapter_number > len(entry.episode_titles):
            return None
        return entry.episode_titles[chapter_number - 1] or None

    def get_episode_count(self, event_name: str) -> int | None:
        """Return the total number of episodes recorded for ``event_name``, if known."""
        entry = self._find_entry_by_name(event_name)
        if entry is None or not entry.episode_titles:
            return None
        return len(entry.episode_titles)

    def find_episode_number(self, event_name: str, subtitle: str) -> int | None:
        """Map an episode subtitle (e.g. World Link card title) to its 1-based episode number."""
        sub_norm = _norm(subtitle)
        if len(sub_norm) < 2:
            return None
        entry = self._find_entry_by_name(event_name) if event_name else None
        if entry is None or not entry.episode_titles:
            return None
        for idx, ep in enumerate(entry.episode_titles, start=1):
            if _norm(ep) == sub_norm:
                return idx
        best_idx: int | None = None
        best_score = 0.0
        for idx, ep in enumerate(entry.episode_titles, start=1):
            ep_norm = _norm(ep)
            if not ep_norm:
                continue
            ratio = difflib.SequenceMatcher(None, sub_norm, ep_norm).ratio()
            if ratio > best_score:
                best_score = ratio
                best_idx = idx
        return best_idx if best_score >= 0.78 else None

    def fetch_event_dialogues(
        self,
        work_dir: Path,
        event_name: str,
        *,
        from_chapter: int = 1,
        allow_network: bool = True,
    ) -> dict[int, list[str]]:
        """Fetch and cache normalized dialogue lines per chapter for ``event_name``.

        Uses Moesekai's public scenario CDN (Cloudflare main + EdgeOne backup)
        and caches compact normalized lines under ``work/scenario_cache/``.
        """
        entry = self._find_entry_by_name(event_name)
        if entry is None or not entry.assetbundle_name or not entry.scenario_ids:
            return {}

        cache_dir = work_dir / SCENARIO_CACHE_DIRNAME
        cache_stem = f"unit_{abs(entry.event_id)}" if entry.event_id < 0 else f"event_{entry.event_id}"
        cache_file = cache_dir / f"{cache_stem}.json"
        cached: dict[int, list[str]] = {}
        if cache_file.is_file():
            try:
                raw_map = json.loads(cache_file.read_text(encoding="utf-8"))
                if isinstance(raw_map, dict):
                    for k, v in raw_map.items():
                        if isinstance(v, list):
                            cached[int(k)] = [str(s) for s in v if s]
            except (OSError, ValueError, TypeError):
                cached = {}

        updated = False
        for idx, sc_id in enumerate(entry.scenario_ids, start=1):
            if idx < from_chapter or not sc_id:
                continue
            if cached.get(idx):
                continue
            if not allow_network:
                continue
            if entry.event_id < 0:
                urls = tuple(
                    f"{domain}/sekai-jp-assets/scenario/unitstory/{entry.assetbundle_name}/{sc_id}.json"
                    for domain in SCENARIO_DOMAINS
                )
            else:
                urls = tuple(
                    f"{domain}/sekai-jp-assets/event_story/{entry.assetbundle_name}/scenario/{sc_id}.json"
                    for domain in SCENARIO_DOMAINS
                )
            payload = _fetch_json(urls, timeout=8.0)
            if not isinstance(payload, dict):
                continue
            talks: list[str] = []
            for item in payload.get("TalkData") or []:
                if isinstance(item, dict):
                    normed = _norm(str(item.get("Body") or ""))
                    if len(normed) >= 5:
                        talks.append(normed)
            if talks:
                cached[idx] = talks
                updated = True

        if updated:
            try:
                cache_dir.mkdir(parents=True, exist_ok=True)
                tmp = cache_file.with_suffix(".json.tmp")
                tmp.write_text(
                    json.dumps({str(k): v for k, v in sorted(cached.items())}, ensure_ascii=False),
                    encoding="utf-8",
                )
                tmp.replace(cache_file)
            except OSError:
                pass
        return cached


def match_dialogue_candidates(
    ocr_texts: list[str],
    chapter_dialogues: dict[int, list[str]],
    *,
    min_chapter: int = 1,
) -> dict[int, tuple[float, int]]:
    """Return ``{chapter: (best_score, best_line_index)}`` for all matching chapters ``>= min_chapter``."""
    if not chapter_dialogues or not ocr_texts:
        return {}
    joined = _norm("".join(ocr_texts))
    candidates = [s for s in (_norm(t) for t in ocr_texts) if len(s) >= 6]
    if len(joined) >= 6 and joined not in candidates:
        candidates.insert(0, joined)
    if not candidates:
        return {}

    matched: dict[int, tuple[float, int]] = {}
    for ch, lines in sorted(chapter_dialogues.items()):
        if ch < min_chapter or not lines:
            continue
        ch_best = 0.0
        ch_idx = 0
        for probe in candidates:
            for idx, raw_line in enumerate(lines):
                line = _norm(raw_line)
                if len(line) < 5:
                    continue
                if len(probe) >= 7 and (probe in line or line in probe):
                    ratio = 0.98
                else:
                    ratio = difflib.SequenceMatcher(None, probe, line).ratio()
                if ratio > ch_best:
                    ch_best = ratio
                    ch_idx = idx
        if ch_best >= 0.78:
            matched[ch] = (ch_best, ch_idx)
    return matched


def match_chapter_by_dialogue(
    ocr_texts: list[str],
    chapter_dialogues: dict[int, list[str]],
    *,
    min_chapter: int = 1,
) -> int | None:
    """Match OCR dialogue text from the bottom speech box to a unique chapter number.

    Only considers chapters ``>= min_chapter`` and requires a strong, unambiguous
    match (exact substring or >= 0.78 sequence similarity on >= 6 normalized chars)
    so short generic lines like 'うん' or 'そうだね' never cause false chapter jumps.
    """
    matched = match_dialogue_candidates(ocr_texts, chapter_dialogues, min_chapter=min_chapter)
    if not matched:
        return None
    ordered = sorted(matched.items(), key=lambda kv: kv[1][0], reverse=True)
    best_ch, (best_score, _best_idx) = ordered[0]
    if len(ordered) > 1:
        second_score = ordered[1][1][0]
        if best_score - second_score < 0.08:
            return None
    return best_ch


class ContinuousDialogueTracker:
    """Tracks continuous-reading chapter transitions via multi-line dialogue confirmation.

    - Requires ``confirm_lines`` (default 3) consecutive distinct dialogue lines
      that narrow down to a single chapter ``> current_chapter`` before advancing.
      If 3 lines are still ambiguous across multiple chapters, continues scanning
      until a unique chapter is locked.
    - Dynamically switches between normal polling and high-frequency polling
      (``fast_mode``): speeds up when approaching the tail of the current chapter
      or while collecting candidate lines, and stays fast for ``settle_lines``
      distinct lines in the new chapter before slowing back down.
    """

    def __init__(
        self,
        start_chapter: int,
        *,
        confirm_lines: int = 3,
        settle_lines: int = 3,
        near_end_ratio: float = 0.78,
        near_end_min_tail: int = 8,
    ) -> None:
        self.current_chapter = start_chapter
        self.confirm_lines = max(1, confirm_lines)
        self.settle_lines = max(1, settle_lines)
        self.near_end_ratio = near_end_ratio
        self.near_end_min_tail = max(1, near_end_min_tail)
        self.fast_mode = False
        self._last_probe_norm = ""
        self._candidate_chapters: set[int] = set()
        self._candidate_streak = 0
        self._post_switch_streak = self.settle_lines
        self._near_end = False

    def _is_line_near_end(self, chapter: int, line_idx: int, chapter_dialogues: dict[int, list[str]]) -> bool:
        lines = chapter_dialogues.get(chapter) or []
        total = len(lines)
        if total <= 0:
            return False
        tail_count = max(self.near_end_min_tail, int(round(total * (1.0 - self.near_end_ratio))))
        return line_idx >= max(0, total - tail_count)

    def _refresh_fast_mode(self) -> None:
        self.fast_mode = bool(
            self._near_end
            or self._candidate_streak > 0
            or self._post_switch_streak < self.settle_lines
        )

    def observe(
        self,
        ocr_texts: list[str],
        chapter_dialogues: dict[int, list[str]],
    ) -> int | None:
        """Feed one OCR reading of the bottom dialogue box; return new chapter when locked."""
        if not ocr_texts or not chapter_dialogues:
            return None
        probe_norm = _norm("".join(ocr_texts))
        if len(probe_norm) < 6:
            return None
        # Deduplicate repeated OCR polls of the same on-screen dialogue line.
        if self._last_probe_norm and (
            probe_norm == self._last_probe_norm
            or difflib.SequenceMatcher(None, probe_norm, self._last_probe_norm).ratio() >= 0.93
        ):
            return None

        matches = match_dialogue_candidates(ocr_texts, chapter_dialogues, min_chapter=self.current_chapter)
        if not matches:
            return None

        self._last_probe_norm = probe_norm
        top_score = max(score for score, _idx in matches.values())
        strong = {ch for ch, (sc, _idx) in matches.items() if sc >= top_score - 0.08}

        if self.current_chapter in strong:
            if len(strong) == 1 or self._candidate_streak == 0:
                # Confirmed still in current chapter: update tail detection & post-switch settle count.
                self._candidate_chapters.clear()
                self._candidate_streak = 0
                _sc, line_idx = matches[self.current_chapter]
                self._near_end = self._is_line_near_end(self.current_chapter, line_idx, chapter_dialogues)
                if self._post_switch_streak < self.settle_lines:
                    self._post_switch_streak += 1
            self._refresh_fast_mode()
            return None

        next_chs = {ch for ch in strong if ch > self.current_chapter}
        if not next_chs:
            self._refresh_fast_mode()
            return None

        if not self._candidate_chapters:
            self._candidate_chapters = set(next_chs)
            self._candidate_streak = 1
        else:
            overlap = self._candidate_chapters & next_chs
            if overlap:
                self._candidate_chapters = overlap
                self._candidate_streak += 1
            else:
                self._candidate_chapters = set(next_chs)
                self._candidate_streak = 1

        if self._candidate_streak >= self.confirm_lines and len(self._candidate_chapters) == 1:
            new_ch = next(iter(self._candidate_chapters))
            self.current_chapter = new_ch
            self._candidate_chapters.clear()
            self._candidate_streak = 0
            self._post_switch_streak = 0
            _sc, line_idx = matches[new_ch]
            self._near_end = self._is_line_near_end(new_ch, line_idx, chapter_dialogues)
            self._refresh_fast_mode()
            return new_ch

        self._refresh_fast_mode()
        return None


class EventDisambiguator:
    """Identify which candidate event is currently playing via story dialogue OCR."""

    def __init__(self, candidates: list[str], *, confirm_lines: int = 2) -> None:
        self.candidates: set[str] = {c for c in candidates if c}
        self.confirm_lines = max(1, confirm_lines)
        self.resolved: str | None = None
        self._last_probe_norm = ""
        self._narrowed: set[str] = set()
        self._streak = 0

    def observe(
        self,
        ocr_texts: list[str],
        candidate_dialogues: dict[str, list[str]],
    ) -> str | None:
        """Feed one dialogue box OCR reading; return unique event name once locked."""
        if self.resolved is not None or not ocr_texts or not candidate_dialogues:
            return self.resolved
        probe_norm = _norm("".join(ocr_texts))
        if len(probe_norm) < 6:
            return None
        if self._last_probe_norm and (
            probe_norm == self._last_probe_norm
            or difflib.SequenceMatcher(None, probe_norm, self._last_probe_norm).ratio() >= 0.93
        ):
            return None

        # Reuse dialogue candidate matching by mapping candidate event names to integer keys.
        names = [name for name in sorted(self.candidates) if candidate_dialogues.get(name)]
        if not names:
            return None
        indexed = {idx + 1: candidate_dialogues[name] for idx, name in enumerate(names)}
        matches = match_dialogue_candidates(ocr_texts, indexed, min_chapter=1)
        if not matches:
            return None

        self._last_probe_norm = probe_norm
        top_score = max(score for score, _line_idx in matches.values())
        strong_names = {
            names[idx - 1] for idx, (sc, _line_idx) in matches.items() if sc >= top_score - 0.08
        }
        if not strong_names:
            return None

        if not self._narrowed:
            self._narrowed = set(strong_names)
            self._streak = 1
        else:
            overlap = self._narrowed & strong_names
            if overlap:
                self._narrowed = overlap
                self._streak += 1
            else:
                self._narrowed = set(strong_names)
                self._streak = 1

        if self._streak >= self.confirm_lines and len(self._narrowed) == 1:
            self.resolved = next(iter(self._narrowed))
            return self.resolved
        return None
