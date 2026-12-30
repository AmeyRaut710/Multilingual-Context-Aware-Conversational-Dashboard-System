import re
from difflib import SequenceMatcher
from typing import Optional, List, Dict, Any, Tuple
from app.models.schemas import ChartConfig, KPIConfig
from app.services.session_service import SessionData


class ContextService:
    PRONOUN_TOKENS = [
        "it", "this", "that", "the chart", "that chart", "this chart", "current chart",
        "existing chart", "previous chart", "last chart", "visualization", "this visualization",
        "chart ko", "chart la", "use", "usse", "isse", "isko", "usko",
        "त्याला", "तो", "ते", "हा", "याला", "त्या", "त्या चार्टला", "तो चार्ट",
        "या चार्ट", "या chart", "हा चार्ट", "हा chart", "त्या चार्ट", "त्या chart",
        "इस चार्ट", "इस chart", "चा चार्ट",
    ]

    ORDINAL_INDEX_MAP = [
        (["first", "1st", "chart 1", "chart one", "pahila", "pehla", "पहिला", "पहला", "pratham"], 0),
        (["second", "2nd", "chart 2", "chart two", "dusra", "doosra", "दूसरा", "दुसरा"], 1),
        (["third", "3rd", "chart 3", "chart three", "tisra", "teesra", "तीसरा", "तिसरा"], 2),
        (["fourth", "4th", "chart 4", "chart four", "chautha", "चौथा"], 3),
    ]
    LAST_CHART_TOKENS = [
        "last chart", "latest chart", "newest chart", "most recent chart",
        "previous chart", "recent chart", "aakhri chart", "shevatcha chart", "शेवटचा चार्ट",
    ]

    @staticmethod
    def normalize_title(title: str) -> str:
        cleaned = re.sub(r"[_\-]+", " ", (title or "").lower())
        cleaned = re.sub(r"[^\w\s\u0900-\u097F]", " ", cleaned)
        return re.sub(r"\s+", " ", cleaned).strip()

    @classmethod
    def strip_target_reference(
        cls,
        text: str,
        chart: Optional[ChartConfig],
        matched_span: Optional[str] = None,
    ) -> str:
        """Removes the matched chart title or ID from text before extracting operation parameters."""
        if not text:
            return text
        if matched_span and matched_span in text:
            stripped = text.replace(matched_span, " ", 1)
            return re.sub(r"\s+", " ", stripped).strip()
        if matched_span:
            pat = re.compile(re.escape(matched_span), re.IGNORECASE)
            if pat.search(text):
                stripped = pat.sub(" ", text, count=1)
                return re.sub(r"\s+", " ", stripped).strip()
        if chart:
            for cand in (chart.id, chart.title):
                if cand:
                    pat = re.compile(r"(?<!\w)" + re.escape(cand) + r"(?!\w)", re.IGNORECASE)
                    if pat.search(text):
                        stripped = pat.sub(" ", text, count=1)
                        return re.sub(r"\s+", " ", stripped).strip()
        return text

    @classmethod
    def resolve_target_chart_detailed(cls, text: str, session: SessionData) -> Dict[str, Any]:
        """
        5-tier chart identification priority:
        1. Exact chart ID or exact chart title match.
        2. Case-insensitive exact chart title match.
        3. Normalized title match (ignoring punctuation/underscores/extra whitespace).
        4. Unambiguous fuzzy title or column+metric match (never guesses on ties).
        5. Ordinal / pronoun / context-based reference when title is omitted.
        """
        charts = session.charts
        if not charts:
            return {
                "chart": None,
                "is_ref": False,
                "match_type": "none",
                "matched_span": None,
                "ambiguous_candidates": [],
            }

        raw_text = (text or "").strip()
        text_lower = raw_text.lower()

        # 0. Chart ID & explicit ordinals ("first chart", "last chart", etc.)
        for chart in charts:
            if chart.id.lower() in text_lower:
                return {
                    "chart": chart,
                    "is_ref": True,
                    "match_type": "id",
                    "matched_span": chart.id,
                    "ambiguous_candidates": [],
                }

        if any(re.search(r"\b" + re.escape(tok) + r"\b", text_lower) for tok in cls.LAST_CHART_TOKENS):
            return {
                "chart": charts[-1],
                "is_ref": True,
                "match_type": "ordinal",
                "matched_span": None,
                "ambiguous_candidates": [],
            }

        for tokens, idx in cls.ORDINAL_INDEX_MAP:
            for tok in tokens:
                if re.search(r"\b" + re.escape(tok) + r"\b", text_lower) or (
                    tok in text_lower and any(ord(ch) > 127 for ch in tok)
                ):
                    if idx < len(charts):
                        return {
                            "chart": charts[idx],
                            "is_ref": True,
                            "match_type": "ordinal",
                            "matched_span": None,
                            "ambiguous_candidates": [],
                        }

        # 1. Exact chart title match (case-sensitive, longest matching title wins)
        exact_hits: List[Tuple[int, ChartConfig, str]] = []
        for chart in charts:
            if not chart.title:
                continue
            m = re.search(r"(?<!\w)" + re.escape(chart.title) + r"(?!\w)", raw_text)
            if m:
                exact_hits.append((len(chart.title), chart, m.group(0)))
        if exact_hits:
            max_len = max(h[0] for h in exact_hits)
            best = [h for h in exact_hits if h[0] == max_len]
            if len(best) == 1:
                return {
                    "chart": best[0][1],
                    "is_ref": True,
                    "match_type": "exact",
                    "matched_span": best[0][2],
                    "ambiguous_candidates": [],
                }
            return {
                "chart": None,
                "is_ref": True,
                "match_type": "ambiguous",
                "matched_span": best[0][2],
                "ambiguous_candidates": [b[1] for b in best],
            }

        # 2. Case-insensitive exact match (longest matching title wins)
        ci_hits: List[Tuple[int, ChartConfig, str]] = []
        for chart in charts:
            if not chart.title:
                continue
            m = re.search(r"(?<!\w)" + re.escape(chart.title) + r"(?!\w)", raw_text, re.IGNORECASE)
            if m:
                ci_hits.append((len(chart.title), chart, m.group(0)))
        if ci_hits:
            max_len = max(h[0] for h in ci_hits)
            best = [h for h in ci_hits if h[0] == max_len]
            if len(best) == 1:
                return {
                    "chart": best[0][1],
                    "is_ref": True,
                    "match_type": "case_insensitive",
                    "matched_span": best[0][2],
                    "ambiguous_candidates": [],
                }
            return {
                "chart": None,
                "is_ref": True,
                "match_type": "ambiguous",
                "matched_span": best[0][2],
                "ambiguous_candidates": [b[1] for b in best],
            }

        # 3. Normalized title match (strips underscores/hyphens/punctuation cleanly)
        norm_text = cls.normalize_title(raw_text)
        norm_hits: List[Tuple[int, ChartConfig]] = []
        for chart in charts:
            norm_title = cls.normalize_title(chart.title)
            if norm_title and re.search(r"(?<!\w)" + re.escape(norm_title) + r"(?!\w)", norm_text):
                norm_hits.append((len(norm_title), chart))
        if norm_hits:
            max_len = max(h[0] for h in norm_hits)
            best = [h for h in norm_hits if h[0] == max_len]
            if len(best) == 1:
                return {
                    "chart": best[0][1],
                    "is_ref": True,
                    "match_type": "normalized",
                    "matched_span": None,
                    "ambiguous_candidates": [],
                }
            return {
                "chart": None,
                "is_ref": True,
                "match_type": "ambiguous",
                "matched_span": None,
                "ambiguous_candidates": [b[1] for b in best],
            }

        # 4a. Unambiguous fuzzy title match over sliding word windows in normalized text
        # Skip if command clearly intends to create a brand-new chart ("create a bar chart of ...")
        has_new_create = bool(re.search(r"\b(create|make a new|draw|plot|new chart|banao|banav|banva)\b", text_lower))
        if not has_new_create:
            text_words = norm_text.split()
            fuzzy_scores: List[Tuple[float, ChartConfig, str]] = []
            for chart in charts:
                norm_title = cls.normalize_title(chart.title)
                t_words = norm_title.split()
                if len(t_words) < 2 or not text_words:
                    continue
                best_ratio = 0.0
                best_span = ""
                min_w = max(2, len(t_words) - 1)
                max_w = min(len(text_words), len(t_words) + 1)
                for w_len in range(min_w, max_w + 1):
                    for i in range(0, len(text_words) - w_len + 1):
                        window = " ".join(text_words[i : i + w_len])
                        ratio = SequenceMatcher(None, window, norm_title).ratio()
                        if ratio > best_ratio:
                            best_ratio = ratio
                            best_span = window
                if best_ratio >= 0.80:
                    fuzzy_scores.append((best_ratio, chart, best_span))

            if fuzzy_scores:
                fuzzy_scores.sort(key=lambda x: x[0], reverse=True)
                top_ratio = fuzzy_scores[0][0]
                near_tied = [item for item in fuzzy_scores if (top_ratio - item[0]) < 0.08]
                if len(near_tied) == 1:
                    return {
                        "chart": near_tied[0][1],
                        "is_ref": True,
                        "match_type": "fuzzy",
                        "matched_span": near_tied[0][2],
                        "ambiguous_candidates": [],
                    }
                return {
                    "chart": None,
                    "is_ref": True,
                    "match_type": "ambiguous",
                    "matched_span": None,
                    "ambiguous_candidates": [item[1] for item in near_tied],
                }

        # 4b. Score charts referenced by metric + grouping column + title keyword overlap
        # Skip column-based guessing when command clearly intends to create/show a new chart (unless modifying/deleting)
        is_creation_command = any(
            re.search(r"\b" + re.escape(w) + r"\b", text_lower) if w.isascii() else (w in text_lower)
            for w in [
                "create", "draw", "plot", "banao", "banav", "banva", "tayar kara",
                "dikhao", "dakhva", "dakhav", "बनाओ", "बनवा", "दिखाओ", "दाखवा", "तयार करा",
            ]
        ) and not any(
            re.search(r"\b" + re.escape(w) + r"\b", text_lower) if w.isascii() else (w in text_lower)
            for w in [
                "change", "convert", "switch", "modify", "update", "replace", "rename",
                "sort", "delete", "remove", "select", "rotate", "fix", "badal", "badlo", "badla",
                "बदल", "हटाओ", "काढा", "नाव", "नाम",
            ]
        )
        has_pronoun = any(
            re.search(r"\b" + re.escape(p) + r"\b", text_lower)
            if not any(ord(ch) > 127 for ch in p)
            else (p in text_lower)
            for p in cls.PRONOUN_TOKENS
        )
        scored_matches: List[Tuple[int, ChartConfig]] = []
        stop_words = {"of", "by", "in", "the", "a", "to", "for", "and", "distribution", "chart"}
        if not is_creation_command:
            for chart in charts:
                score = 0
                if chart.y_col:
                    y_clean = chart.y_col.lower().replace("_", " ")
                    if re.search(r"(?<!\w)" + re.escape(y_clean) + r"(?!\w)", text_lower) or chart.y_col.lower() in text_lower:
                        score += 1
                if chart.x_col:
                    x_clean = chart.x_col.lower().replace("_", " ")
                    if re.search(r"(?<!\w)" + re.escape(x_clean) + r"(?!\w)", text_lower) or chart.x_col.lower() in text_lower:
                        score += 2
                title_kws = [w for w in cls.normalize_title(chart.title).split() if len(w) >= 3 and w not in stop_words]
                kw_hits = sum(1 for kw in title_kws if re.search(r"(?<!\w)" + re.escape(kw) + r"(?!\w)", norm_text))
                if kw_hits >= 2:
                    score += kw_hits
                if score > 0:
                    scored_matches.append((score, chart))

        if scored_matches:
            max_score = max(s for s, _ in scored_matches)
            top_charts = [c for s, c in scored_matches if s == max_score]
            if len(top_charts) == 1:
                return {
                    "chart": top_charts[0],
                    "is_ref": True,
                    "match_type": "fuzzy",
                    "matched_span": None,
                    "ambiguous_candidates": [],
                }
            # Tied charts: only resolve via selected_chart_id when pronoun/implicit pointer is also used
            if has_pronoun and session.selected_chart_id:
                for c in top_charts:
                    if c.id == session.selected_chart_id:
                        return {
                            "chart": c,
                            "is_ref": True,
                            "match_type": "context",
                            "matched_span": None,
                            "ambiguous_candidates": [],
                        }
            return {
                "chart": None,
                "is_ref": True,
                "match_type": "ambiguous",
                "matched_span": None,
                "ambiguous_candidates": top_charts,
            }

        # 5. Context-based pronoun or implicit reference resolution when title is omitted
        is_implicit_reference = has_pronoun or any(
            w in text_lower
            for w in [
                "change to", "badla", "badlo", "badal", "convert to", "switch to",
                "overlapping", "overlap", "make it", "adjust", "sort", "top ",
                "title", "rename", "readable", "width", "height", "spacing", "rotate",
                "categories", "aggregation", "metric", "grouping", "not looking good",
                "confusing", "replace ",
            ]
        )

        if is_implicit_reference:
            if session.selected_chart_id:
                for c in charts:
                    if c.id == session.selected_chart_id:
                        return {
                            "chart": c,
                            "is_ref": True,
                            "match_type": "context",
                            "matched_span": None,
                            "ambiguous_candidates": [],
                        }
            if session.last_modified_chart_id:
                for c in charts:
                    if c.id == session.last_modified_chart_id:
                        return {
                            "chart": c,
                            "is_ref": True,
                            "match_type": "context",
                            "matched_span": None,
                            "ambiguous_candidates": [],
                        }
            if len(charts) == 1:
                return {
                    "chart": charts[0],
                    "is_ref": True,
                    "match_type": "context",
                    "matched_span": None,
                    "ambiguous_candidates": [],
                }
            return {
                "chart": charts[-1],
                "is_ref": True,
                "match_type": "context",
                "matched_span": None,
                "ambiguous_candidates": [],
            }

        if len(charts) == 1:
            return {
                "chart": charts[0],
                "is_ref": False,
                "match_type": "single_default",
                "matched_span": None,
                "ambiguous_candidates": [],
            }

        return {
            "chart": None,
            "is_ref": False,
            "match_type": "none",
            "matched_span": None,
            "ambiguous_candidates": [],
        }

    @classmethod
    def get_chart_registry(cls, session: SessionData) -> List[Dict[str, Any]]:
        """
        Returns the full metadata registry for every chart currently on the dashboard.
        """
        registry: List[Dict[str, Any]] = []
        for chart in session.charts:
            orientation = "horizontal" if chart.chart_type == "horizontal_bar" else (chart.orientation or "vertical")
            registry.append({
                "chart_id": chart.id,
                "current_title": chart.title,
                "chart_type": chart.chart_type,
                "x_axis": chart.x_col,
                "y_axis": chart.y_col,
                "grouping_column": chart.x_col,
                "metric_column": chart.y_col,
                "color_column": chart.color_col,
                "aggregation": chart.agg,
                "sorting": chart.sort_order,
                "top_n": chart.top_n,
                "filters": list(chart.filter_conditions or []),
                "orientation": orientation,
                "dimensions": {"width": chart.width, "height": chart.height},
                "labels": {
                    "rotate_labels": bool((chart.layout_options or {}).get("rotate_labels")),
                    "fix_label_overlap": bool((chart.layout_options or {}).get("fix_label_overlap")),
                    "show_data_labels": (chart.layout_options or {}).get("show_data_labels"),
                    "show_legend": (chart.layout_options or {}).get("show_legend"),
                    "show_axis_labels": (chart.layout_options or {}).get("show_axis_labels"),
                    "title_align": (chart.layout_options or {}).get("title_align"),
                },
                "complete_configuration": chart.model_dump(exclude={"plotly_spec"}),
            })
        return registry

    @classmethod
    def resolve_target_chart(cls, text: str, session: SessionData) -> Tuple[Optional[ChartConfig], bool]:
        """
        Backward-compatible wrapper returning (resolved_chart, is_explicitly_referenced_or_pronoun).
        """
        res = cls.resolve_target_chart_detailed(text, session)
        return res["chart"], res["is_ref"]

    @classmethod
    def record_turn(
        cls,
        session: SessionData,
        user_command: str,
        system_response: str,
        intent: str,
        affected_id: Optional[str] = None,
        source: str = "text",
        detected_language: str = "English",
    ):
        session.command_history.append({
            "user_command": user_command,
            "system_response": system_response,
            "intent": intent,
            "source": source,
            "detected_language": detected_language,
            "affected_id": affected_id,
            "charts_count": len(session.charts),
            "kpis_count": len(session.kpis)
        })
        if affected_id and affected_id.startswith("chart_"):
            session.last_modified_chart_id = affected_id

context_service = ContextService()

