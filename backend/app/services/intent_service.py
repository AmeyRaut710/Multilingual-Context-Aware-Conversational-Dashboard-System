import re
from typing import Dict, Any, Tuple, Optional, List
from app.services.language_service import language_service
from app.services.validation_service import validation_service
from app.services.context_service import context_service
from app.services.ambiguity_service import ambiguity_service
from app.services.normalization_service import normalization_service
from app.services.session_service import SessionData
from app.models.schemas import CommandResponse, ClarificationQuestion, ChartConfig

class IntentService:
    @classmethod
    def parse_command(
        cls,
        command: str,
        session: SessionData,
        forced_chart_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Parses multilingual natural language command using language-aware
        normalization before intent, entity, and context resolution.
        """
        raw_text = command.strip()
        lang = language_service.detect_language(raw_text)
        raw_lower = raw_text.lower()

        # 0. Guard against empty or filler speech transcripts
        clean_chars = re.sub(r'[\s.,!?;:\-]+', '', raw_lower)
        if not raw_text or len(clean_chars) < 2 or raw_lower.strip(".!? ") in {"um", "uh", "uhh", "hmm", "hm", "ah", "er", "erm", "ok", "okay", "hello", "hi"}:
            return {
                "intent": "UNCLEAR",
                "language": lang,
                "normalized_command": raw_lower,
                "entities": {"raw_text": raw_text}
            }

        available_cols = session.dataset_meta.columns if session.dataset_meta else []
        col_names = [c.name for c in available_cols]
        numeric_cols = [c.name for c in available_cols if c.dtype == "numeric"]

        # 1. Check if this is an answer to a pending clarification
        if session.pending_clarification:
            orig_intent, merged_entities = ambiguity_service.resolve_clarification(session, raw_text)
            if orig_intent:
                return {
                    "intent": orig_intent,
                    "language": lang,
                    "normalized_command": raw_lower,
                    "entities": merged_entities,
                    "is_clarification_response": True
                }

        # 1b. Multilingual Command Normalization Layer (ASR repair + canonical vocabulary)
        norm_res = normalization_service.normalize(
            raw_text, available_columns=available_cols, has_chart_context=bool(session.charts)
        )
        text = norm_res["normalized_text"] or raw_text
        text_lower = text.lower()
        norm_meta = {
            "normalized_command": text,
            "transformations": norm_res["transformations"],
        }

        def _with_norm(payload: Dict[str, Any]) -> Dict[str, Any]:
            payload.setdefault("normalized_command", text)
            if norm_res["transformations"] and isinstance(payload.get("entities"), dict):
                payload["entities"].setdefault("normalization", norm_res["transformations"])
            return payload

        # 2. Check for Ambiguity first
        # A. Missing target chart when user says "change that chart"
        chart_ambiguity = ambiguity_service.check_chart_modification_ambiguity(text, session)
        if chart_ambiguity:
            session.pending_clarification = chart_ambiguity
            return _with_norm({
                "intent": "AMBIGUOUS",
                "language": lang,
                "clarification": chart_ambiguity
            })

        # B. Missing metric for Top N / bare incomplete KPI/chart phrases
        metric_ambiguity = ambiguity_service.check_metric_ambiguity(text, session, numeric_cols)
        if metric_ambiguity:
            session.pending_clarification = metric_ambiguity
            return _with_norm({
                "intent": "AMBIGUOUS",
                "language": lang,
                "clarification": metric_ambiguity
            })

        # 3. Intent Classification Rules
        # Resolve chart target against raw_text BEFORE normalization so existing chart titles are never corrupted
        if forced_chart_id:
            forced_obj = next((c for c in session.charts if c.id == forced_chart_id), None)
            target_info = {
                "chart": forced_obj,
                "is_ref": forced_obj is not None,
                "match_type": "id" if forced_obj else "none",
                "matched_span": None,
                "ambiguous_candidates": [],
            }
        else:
            target_info = context_service.resolve_target_chart_detailed(raw_text, session)

        explicit_chart_targeted = target_info.get("match_type") in (
            "exact", "case_insensitive", "normalized", "fuzzy", "id", "ordinal"
        ) or any(w in text_lower for w in ["this chart", "that chart", "chart madhun", "chart from"])

        # Filter / Slicer removals (distinguish chart-specific filter removal from dashboard-wide filter removal)
        if any(w in text_lower for w in [
            "clear filter", "clear the filter", "reset filter", "reset filters", "remove filter",
            "remove the filter", "clear all filters", "remove all filters", "clear slicer", "remove slicer",
            "filter hatao", "filter kadha", "फिल्टर हटाओ", "फिल्टर काढा"
        ]):
            if explicit_chart_targeted and not any(w in text_lower for w in ["dashboard", "all filters", "slicer", "स्लाइसर"]):
                if target_info.get("match_type") == "ambiguous" and target_info.get("ambiguous_candidates"):
                    opts = [f"{c.title} (ID: {c.id})" for c in target_info["ambiguous_candidates"]]
                    clar = ClarificationQuestion(
                        question="Multiple charts match your request. Which chart's filter would you like to remove?",
                        parameter_needed="target_chart",
                        options=opts,
                        original_intent="CHART_MODIFY",
                        partial_entities={"raw_command": raw_text},
                    )
                    session.pending_clarification = clar
                    return _with_norm({"intent": "AMBIGUOUS", "language": lang, "clarification": clar})
                tc = target_info.get("chart")
                rem_text = context_service.strip_target_reference(raw_text, tc, target_info.get("matched_span"))
                matched_col = validation_service.find_best_matching_column(rem_text, available_cols, preferred_dtype="categorical")
                return _with_norm(cls._build_modify_payload(
                    lang, tc, "REMOVE_CHART_FILTER", {"column": matched_col.name if matched_col else None}, raw_text
                ))

            clear_col = None
            if not any(w in text_lower for w in ["all", "sab", "sarva", "सगळे", "सभी"]):
                matched_col = validation_service.find_best_matching_column(text, available_cols, preferred_dtype="categorical")
                if matched_col:
                    clear_col = matched_col.name
            return {"intent": "REMOVE_FILTER", "language": lang, "entities": {"column": clear_col}}

        # Slicer Creation Intent (never intercept an explicit chart rename command)
        is_explicit_rename_early = bool(
            re.search(
                r'(?:rename|change\s+(?:the\s+)?(?:chart\s+)?(?:name|title)|update\s+(?:the\s+)?(?:chart\s+)?(?:name|title)|ch[ae]?\s+naa?v|k[aei]?\s+naam|चे\s+नाव|चं\s+नाव|च\s+नाव|चा\s+नाव|का\s+नाम)',
                text_lower,
            )
        )
        has_slicer_word = (not is_explicit_rename_early) and any(w in text_lower for w in [
            "slicer", "slicers", "स्लाइसर", "स्लाइसर्स", "स्लाइज़र", "स्लायसर",
            "filter control", "filter bar", "add filter for", "add filters for", "add filter of"
        ])
        if (
            not has_slicer_word
            and any(w in text_lower for w in ["filter", "filters", "फिल्टर"])
            and (
                any(w in text_lower for w in ["add", "create", "banao", "banav", "tayar", "lagao", "lava", "lav", "बनाओ", "लाव", "लावा"])
            )
            and not any(w in text_lower for w in ["remove", "clear", "delete", "reset", "hatao", "kadha", "हटाओ", "काढा"])
        ):
            _, detected_fvals = validation_service.find_filter_column_and_value(text, session.df_working)
            if not detected_fvals:
                has_slicer_word = True

        if has_slicer_word:
            all_slicer_cols = validation_service.find_all_matching_columns(text, available_cols)
            if all_slicer_cols:
                return {
                    "intent": "ADD_SLICER",
                    "language": lang,
                    "entities": {"columns": [c.name for c in all_slicer_cols]}
                }
            else:
                # If user says "add a slicer" with no column mentioned
                cat_cols = validation_service.get_categorical_columns(available_cols)
                cat_names = [c.name for c in cat_cols[:5]]
                clarification = ClarificationQuestion(
                    question=f"Which column would you like to create a slicer for ({', '.join(cat_names)})?",
                    parameter_needed="category_col",
                    options=cat_names,
                    original_intent="ADD_SLICER",
                    partial_entities={"raw_command": text}
                )
                session.pending_clarification = clarification
                return {
                    "intent": "AMBIGUOUS",
                    "language": lang,
                    "clarification": clarification
                }

        # Export Intent (never hijack rename commands whose title mentions export/pdf/html)
        if not is_explicit_rename_early and any(w in text_lower for w in ["export", "download", "save project", "zip", "pdf", "html export", "डैशबोर्ड निर्यात"]):
            export_fmt = "zip"
            if "pdf" in text_lower:
                export_fmt = "pdf"
            elif "html" in text_lower:
                export_fmt = "html"
            return {"intent": "EXPORT_DASHBOARD", "language": lang, "entities": {"format": export_fmt}}

        # Clear Workspace
        if any(w in text_lower for w in ["clear workspace", "reset dashboard", "delete all", "start over"]):
            return {"intent": "CLEAR_WORKSPACE", "language": lang, "entities": {}}

        # Target already resolved above before normalization
        # Delete Chart / REMOVE_CHART (supports both generic and chart-title-specific deletion without requiring the word "chart")
        is_delete_verb = any(
            (w in text_lower) if any(ord(ch) > 127 for ch in w) else bool(re.search(r"\b" + re.escape(w) + r"\b", text_lower))
            for w in ["delete", "remove", "hatao", "kadha", "हटाओ", "काढा"]
        )
        is_non_chart_target = any(w in text_lower for w in ["filter", "filters", "slicer", "slicers", "kpi", "workspace", "फिल्टर", "स्लाइसर", "केपीआय"])
        if is_delete_verb and not is_non_chart_target and (
            any(w in text_lower for w in ["chart", "चार्ट", "visualization"])
            or target_info["chart"] is not None
            or target_info["match_type"] == "ambiguous"
            or re.match(r"^\s*(?:delete|remove)\s+(?:the\s+)?[A-Za-z0-9]", text_lower)
        ):
            if target_info["match_type"] == "ambiguous" and target_info["ambiguous_candidates"]:
                cands = target_info["ambiguous_candidates"]
                opts = [f"{c.title} (ID: {c.id})" for c in cands]
                clar = ClarificationQuestion(
                    question="Multiple charts match your request. Which chart would you like to delete?",
                    parameter_needed="target_chart",
                    options=opts,
                    original_intent="DELETE_CHART",
                    partial_entities={"raw_command": raw_text},
                )
                session.pending_clarification = clar
                return _with_norm({"intent": "AMBIGUOUS", "language": lang, "clarification": clar})
            tc = target_info["chart"]
            if tc is None and len(session.charts) > 1:
                tc = None
            elif tc is None and len(session.charts) == 1 and not re.search(r"(?:named|called)\s+", text_lower):
                tc = session.charts[0]
            return _with_norm({
                "intent": "DELETE_CHART",
                "language": lang,
                "entities": {"target_chart_id": tc.id if tc else None}
            })

        # Standalone Chart Selection (e.g. "Select Sales by Region.")
        if re.match(r"^\s*(?:select|focus(?:\s+on)?)\s+", text_lower) and not any(
            w in text_lower for w in ["change", "convert", "switch", "modify", "rename", "sort", "top", "show", "make", "badal", "badlo", "badla", "delete", "remove"]
        ):
            if target_info["match_type"] == "ambiguous" and target_info["ambiguous_candidates"]:
                cands = target_info["ambiguous_candidates"]
                opts = [f"{c.title} (ID: {c.id})" for c in cands]
                clar = ClarificationQuestion(
                    question="Multiple charts match your request. Which chart would you like to select?",
                    parameter_needed="target_chart",
                    options=opts,
                    original_intent="SELECT_CHART",
                    partial_entities={"raw_command": raw_text},
                )
                session.pending_clarification = clar
                return _with_norm({"intent": "AMBIGUOUS", "language": lang, "clarification": clar})
            tc = target_info["chart"]
            return _with_norm({
                "intent": "SELECT_CHART",
                "language": lang,
                "entities": {"target_chart_id": tc.id if tc else None}
            })

        # Detect chart type, metrics, dimensions, sorting, top_n up front via dedicated schema-grounded resolution
        col_resolution = validation_service.resolve_columns_from_command(text, available_cols)
        extracted_chart_type, chart_token = language_service.extract_chart_type(text)
        top_n, sort_order = language_service.extract_top_n(text)
        metric_col_meta = col_resolution["resolved_y"]
        cat_col_meta = col_resolution["resolved_x"]
        missing_metrics = col_resolution["missing_metrics"]
        date_col_meta = validation_service.get_date_column(available_cols)
        time_group = language_service.extract_time_group(text)
        agg_method, agg_token = language_service.extract_aggregation(text)

        # ---- Unified Existing Chart Modification (CHART_MODIFY) ----
        chart_modify_res = cls._parse_chart_modification(
            text=raw_text,
            text_lower=text_lower,
            lang=lang,
            session=session,
            available_cols=available_cols,
            extracted_chart_type=extracted_chart_type,
            chart_token=chart_token,
            top_n=top_n,
            sort_order=sort_order,
            metric_col_meta=metric_col_meta,
            cat_col_meta=cat_col_meta,
            target_info=target_info,
        )
        if chart_modify_res is not None:
            return _with_norm(chart_modify_res)

        # Hard safeguard: NEVER route any explicit rename / title-update command into CREATE_CHART or CREATE_KPI
        if is_explicit_rename_early:
            opts = [f"{c.title} (ID: {c.id})" for c in session.charts]
            clar = ClarificationQuestion(
                question=(
                    "Which chart would you like to rename, and what should the new title be?"
                    if opts
                    else "There are no charts on the dashboard yet to rename."
                ),
                parameter_needed="target_chart" if opts else "chart_title",
                options=opts,
                original_intent="CHART_MODIFY",
                partial_entities={"raw_command": raw_text},
            )
            if opts:
                session.pending_clarification = clar
                return _with_norm({"intent": "AMBIGUOUS", "language": lang, "clarification": clar})
            return _with_norm(cls._build_modify_payload(lang, None, "UPDATE_CHART_TITLE", {}, raw_text))

        # Top N intent (for creating a new top-N chart when not modifying an existing chart)
        has_top_phrase = (top_n is not None) or any(w in text_lower for w in ["top", "bottom", "highest", "lowest", "टॉप", "sabse jyada", "sarvat jast"])

        # Apply Filter Intent (chart-specific filter when targeting a chart, else dashboard-wide filter)
        if any(w in text_lower for w in ["filter", "filter it", "sirf", "fakta", "fakt", "only", "फक्त", "सिर्फ", "केवल", "फिल्टर", "फ़िल्टर"]):
            # Note: "Show only the top five" is top-N limiting, not a value filter unless a filter value matches or "filter" keyword is used
            if (top_n is not None) and ("filter" not in text_lower and "फिल्टर" not in text_lower):
                pass
            elif explicit_chart_targeted and not any(w in text_lower for w in ["dashboard", "slicer", "स्लाइसर"]):
                tc = target_info.get("chart")
                rem_text = context_service.strip_target_reference(raw_text, tc, target_info.get("matched_span"))
                rem_norm = normalization_service.normalize(rem_text, available_cols, has_chart_context=True)["normalized_text"] or rem_text
                filter_col_obj = validation_service.find_best_matching_column(rem_norm, available_cols, preferred_dtype="categorical")
                pref_col = filter_col_obj.name if filter_col_obj else None
                matched_col, matched_values = validation_service.find_filter_column_and_value(
                    rem_norm, session.df_working, preferred_col=pref_col
                )
                return _with_norm(cls._build_modify_payload(
                    lang,
                    tc,
                    "APPLY_CHART_FILTER",
                    {
                        "column": matched_col or pref_col,
                        "values": matched_values if matched_values else [],
                        "raw_filter_text": rem_text,
                    },
                    raw_text,
                ))
            else:
                target_chart, _ = context_service.resolve_target_chart(text, session)
                filter_col = cat_col_meta.name if cat_col_meta else None
                matched_col, matched_values = validation_service.find_filter_column_and_value(
                    text, session.df_working, preferred_col=filter_col
                )
                return _with_norm({
                    "intent": "APPLY_FILTER",
                    "language": lang,
                    "entities": {
                        "column": matched_col or filter_col,
                        "value": matched_values if matched_values else None,
                        "top_n": top_n,
                        "target_chart_id": target_chart.id if target_chart else None,
                        "raw_text": raw_text
                    }
                })

        # KPI Intent (e.g. "Show total revenue", "Total sales cha KPI banao", "एकूण विक्रीचा KPI तयार करा")
        is_kpi_phrase = any(w in text_lower for w in [
            "kpi", "केपीआई", "केपीआय", "show total", "total revenue", "total sales", "ekun", "kul", "कुल", "एकूण",
            "average revenue", "average profit", "calculate", "ausat", "sarasari", "number of orders",
            "total orders", "minimum ", "maximum ", "sum of "
        ])
        has_chart_word = chart_token is not None or any(w in text_lower for w in ["chart", "plot", "graph", "आलेख", "चार्ट"])

        if is_kpi_phrase and not has_chart_word and metric_col_meta and not cat_col_meta and not time_group:
            return _with_norm({
                "intent": "CREATE_KPI",
                "language": lang,
                "entities": {
                    "metric_col": metric_col_meta.name,
                    "agg": agg_method
                }
            })

        if is_kpi_phrase and not has_chart_word and not metric_col_meta and missing_metrics and numeric_cols:
            clar = ClarificationQuestion(
                question=f"There is no {missing_metrics[0]} column in this dataset. Which numeric metric should I use for the KPI ({', '.join(numeric_cols[:4])})?",
                parameter_needed="metric_col",
                options=numeric_cols[:5],
                original_intent="CREATE_KPI",
                partial_entities={"agg": agg_method, "raw_command": raw_text},
            )
            session.pending_clarification = clar
            return _with_norm({
                "intent": "AMBIGUOUS",
                "language": lang,
                "clarification": clar,
            })

        # Column Exploration Intent
        has_explore_phrase = any(w in text_lower for w in [
            "explore", "inspect", "describe", "column details", "column info", "details of",
            "stats for", "statistics for", "tell me about", "info of", "mahiti", "jankari", "विवरण"
        ])
        if has_explore_phrase and not has_chart_word and not has_top_phrase:
            target_col = validation_service.find_best_matching_column(text, available_cols)
            if target_col:
                return _with_norm({
                    "intent": "EXPLORE_COLUMN",
                    "language": lang,
                    "entities": {"column": target_col.name}
                })

        # Chart Creation Intent (Bar, Line, Pie, etc. or Top N chart)
        has_action_verb = any(w in text_lower for w in [
            "compare", "display", "generate", "banao", "banav", "banva", "dikhao", "dakhva", "dakhav", "tayar kara", "kara",
            "show", "plot", "create", "make", "draw",
            "दिखाओ", "दाखवा", "बनाओ", "बनवा", "बनव", "बनु", "बनू", "तयार करा", "करा"
        ])
        if has_chart_word or has_top_phrase or (has_action_verb and (metric_col_meta or cat_col_meta or time_group or missing_metrics)):
            # Partial/unclear chart utterance with identified grouping column, no metric, no chart type & no clear verb:
            # ask which chart type the user wants instead of guessing blindly.
            if (
                cat_col_meta
                and metric_col_meta is None
                and not missing_metrics
                and chart_token is None
                and has_chart_word
                and not has_action_verb
                and not top_n
                and not time_group
            ):
                clar = ClarificationQuestion(
                    question=f"I identified column '{cat_col_meta.name}' for your chart. Which chart type would you like (Bar, Pie, or Line)?",
                    parameter_needed="chart_type",
                    options=["Bar", "Pie", "Line"],
                    original_intent="CREATE_CHART",
                    partial_entities={
                        "x_col": cat_col_meta.name,
                        "agg": "count",
                        "sort_order": sort_order or "desc",
                        "raw_command": raw_text,
                    },
                )
                session.pending_clarification = clar
                return _with_norm({
                    "intent": "AMBIGUOUS",
                    "language": lang,
                    "clarification": clar,
                })
            # Determine x_col and y_col
            x_col = None
            y_col = metric_col_meta.name if metric_col_meta else None

            # If time dimension mentioned (e.g. "monthly sales"), x is date column
            if time_group and date_col_meta:
                x_col = date_col_meta.name
                if chart_token is None:
                    extracted_chart_type = "line"
            elif cat_col_meta:
                x_col = cat_col_meta.name
            elif date_col_meta and any(w in text_lower for w in ["date", "time", "trend", "daily", "monthly", "yearly"]):
                x_col = date_col_meta.name
                if chart_token is None:
                    extracted_chart_type = "line"

            # If user wants top N, default to horizontal bar for clean display
            if top_n and chart_token is None:
                extracted_chart_type = "horizontal_bar"

            # Guard against missing requested numeric metric (e.g. "Item versus Sales" when "Sales" is not in schema):
            # Never silently replace with Distribution of Item or silently substitute Actual Price!
            if missing_metrics and y_col is None and extracted_chart_type != "histogram":
                missing_name = missing_metrics[0]
                preferred_nums = sorted(
                    numeric_cols,
                    key=lambda n: (0 if "actual" in n.lower() else (1 if "price" in n.lower() else 2), n),
                )
                if x_col:
                    options = preferred_nums[:3] + [f"Count of {x_col}"]
                    alt_text = " or ".join(preferred_nums[:2]) if len(preferred_nums) >= 2 else (preferred_nums[0] if preferred_nums else "another metric")
                    q = f"I found {x_col}, but there is no {missing_name} column in this dataset. Should I use {alt_text} or count the records for each {x_col}?"
                else:
                    options = preferred_nums[:4]
                    q = f"There is no {missing_name} column in this dataset. Which metric column would you like to plot ({', '.join(options)})?"
                clar = ClarificationQuestion(
                    question=q,
                    parameter_needed="missing_metric_choice",
                    options=options,
                    original_intent="CREATE_CHART",
                    partial_entities={
                        "chart_type": extracted_chart_type,
                        "x_col": x_col,
                        "agg": "sum",
                        "top_n": top_n,
                        "sort_order": sort_order or "desc",
                        "time_group": time_group,
                        "raw_command": raw_text,
                    },
                )
                session.pending_clarification = clar
                return _with_norm({
                    "intent": "AMBIGUOUS",
                    "language": lang,
                    "clarification": clar,
                })

            # If neither grouping column nor metric was identified (e.g. "Ek pie chart banao"), ask clearly!
            if x_col is None and y_col is None and available_cols:
                meaningful_cats = validation_service.get_meaningful_categorical_columns(available_cols)
                cat_options = [c.name for c in meaningful_cats[:4]] or [c.name for c in available_cols[:4]]
                readable_chart = f"{extracted_chart_type.replace('_', ' ')} chart"
                clar = ClarificationQuestion(
                    question=f"I heard '{readable_chart}', but I am not sure about the grouping column. Which column should I use?",
                    parameter_needed="group_by",
                    options=cat_options,
                    original_intent="CREATE_CHART",
                    partial_entities={
                        "chart_type": extracted_chart_type,
                        "agg": "count",
                        "top_n": top_n,
                        "sort_order": sort_order or "desc",
                        "time_group": time_group,
                        "raw_command": raw_text,
                    },
                )
                session.pending_clarification = clar
                return _with_norm({
                    "intent": "AMBIGUOUS",
                    "language": lang,
                    "clarification": clar,
                })

            # Categorical-only chart request (e.g. "Region cha pie chart banao"): use count, NOT SUM(unrelated col)
            effective_agg = "count" if (x_col and not y_col and extracted_chart_type != "histogram") else agg_method

            return _with_norm({
                "intent": "CREATE_CHART",
                "language": lang,
                "entities": {
                    "chart_type": extracted_chart_type,
                    "x_col": x_col,
                    "y_col": y_col,
                    "agg": effective_agg,
                    "top_n": top_n,
                    "sort_order": sort_order or "desc",
                    "time_group": time_group
                }
            })

        # Dataset Help / Summary question vs unrecognized command
        if any(w in text_lower for w in [
            "dataset", "data info", "columns", "column", "rows", "row", "summary",
            "describe", "help", "what can you", "what data", "how many", "kitne", "kiti", "kya hai", "mahiti"
        ]):
            return _with_norm({
                "intent": "ASK_QUESTION",
                "language": lang,
                "entities": {"query": raw_text}
            })

        return _with_norm({
            "intent": "UNRECOGNIZED",
            "language": lang,
            "entities": {"query": raw_text, "normalized_query": text}
        })

    @classmethod
    def _build_modify_payload(
        cls,
        lang: str,
        target_chart: Optional[ChartConfig],
        operation: str,
        parameters: Dict[str, Any],
        raw_command: str,
    ) -> Dict[str, Any]:
        return {
            "intent": "CHART_MODIFY",
            "language": lang,
            "entities": {
                "target": {
                    "chart_id": target_chart.id if target_chart else None,
                    "chart_title": target_chart.title if target_chart else None,
                },
                "target_chart_id": target_chart.id if target_chart else None,
                "operation": operation,
                "parameters": parameters,
                "raw_command": raw_command,
            },
        }

    @staticmethod
    def _clean_extracted_title(raw_new: str, available_cols: Optional[List[Any]] = None) -> str:
        cleaned = (raw_new or "").strip().strip("\"' ,:-")
        # Remove optional trailing Marathi/Hindi postpositions ("... sobt", "... thev", "... rakho")
        cleaned = re.sub(
            r'(?:\s+(?:sobt|sobat|सोबत|ठेवा|ठेव|रखो|रख|theva?|rakho?))+$',
            "",
            cleaned,
            flags=re.IGNORECASE,
        ).strip().strip("\"' ,:-")
        if available_cols:
            col_names_l = {
                (c.name if hasattr(c, "name") else str(c)).lower()
                for c in available_cols
            }
            if "region" in col_names_l and "reason" not in col_names_l:
                cleaned = re.sub(r'\b(by|of|vs|versus)\s+reason\b', r'\1 Region', cleaned, flags=re.IGNORECASE)
        return cleaned

    @classmethod
    def _extract_rename_parts(
        cls, raw_text: str, available_cols: Optional[List[Any]] = None
    ) -> Tuple[Optional[str], Optional[str]]:
        """
        Strictly extracts (target_chart_title, new_chart_title) from natural-language
        renaming commands across English, Hindi, Hinglish, Roman Marathi, and Devanagari.
        """
        s = (raw_text or "").strip()
        if not s:
            return None, None

        # A. "<target> ch nav change kar, <New> sobt" / "<target> ka naam badal ke <New> rakho"
        m = re.search(
            r'^(.+?)\s+(?:चे\s+नाव|चं\s+नाव|च\s+नाव|चा\s+नाव|का\s+नाम|ch[ae]?\s+naa?v|k[aei]?\s+naam|(?:chart\s+)?(?:title|name))'
            r'\s+(?:change\s+kar(?:a|o|un)?|badal(?:un|ke|kar)?|badla|badlo|update\s+kar(?:a|o)?|चेंज\s*कर(?:ून)?|बदल(?:ून|कर)?)'
            r'\s*(?:to|as|into|with|karun|ke)?\s*[,:\-]?\s*["\']?(.+?)["\']?'
            r'(?:\s+(?:sobt|sobat|सोबत|ठेवा|ठेव|रखो|रख|करा|करो|कर|theva?|rakho?|rakh|kara|karo|kar))?[.!?]?$',
            s,
            re.IGNORECASE,
        )
        if m and m.group(1).strip() and m.group(2).strip():
            return m.group(1).strip(), cls._clean_extracted_title(m.group(2), available_cols)

        # B. Marathi/Hindi direct "<target> ch nav / ka naam / चे नाव / चं नाव / cha title <New> [thev/rakho/kar]"
        m = re.search(
            r'^(.+?)\s+(?:चे\s+नाव|चं\s+नाव|च\s+नाव|चा\s+नाव|का\s+नाम|ch[ae]?\s+naa?v|k[aei]?\s+naam|ch[aei]?\s+title)'
            r'\s+["\']?(.+?)["\']?(?:\s+(?:sobt|sobat|सोबत|ठेवा|ठेव|रखो|रख|करा|करो|कर|theva?|rakho?|rakh|kara|karo|kar))?[.!?]?$',
            s,
            re.IGNORECASE,
        )
        if m and m.group(1).strip() and m.group(2).strip():
            new_t = cls._clean_extracted_title(m.group(2), available_cols)
            if new_t.lower() not in {"change", "update", "badal", "badlo"}:
                return m.group(1).strip(), new_t

        # C1. "Change its / this chart's / that chart's name/title to <New>"
        m = re.match(
            r"^\s*(?:please\s+)?(?:change|update|modify|replace|edit)\s+(it'?s?|this\s+chart'?s?|that\s+chart'?s?)\s+(?:chart\s+)?(?:name|title)\s+(to|as|into|with)\s+[\"']?(.+?)[\"']?[.!?]?$",
            s,
            re.IGNORECASE,
        )
        if m and m.group(3).strip():
            new_raw = m.group(3).strip()
            if m.group(2).lower() == "with":
                new_raw = re.sub(r"^the\s+", "", new_raw, flags=re.IGNORECASE)
            return "it", cls._clean_extracted_title(new_raw, available_cols)

        # C2. "Change the name/title of [OLD TITLE] to/as/into/with [NEW TITLE]"
        m = re.match(
            r'^\s*(?:please\s+)?(?:change|update|modify|replace|edit)\s+(?:the\s+)?(?:chart\s+)?(?:name|title)\s+(?:of\s+(?:the\s+)?)?(.+?)\s+(to|as|into|with)\s+["\']?(.+?)["\']?[.!?]?$',
            s,
            re.IGNORECASE,
        )
        if m and m.group(1).strip() and m.group(3).strip():
            new_raw = m.group(3).strip()
            if m.group(2).lower() == "with":
                new_raw = re.sub(r"^the\s+", "", new_raw, flags=re.IGNORECASE)
            return m.group(1).strip(), cls._clean_extracted_title(new_raw, available_cols)

        # D. "Rename [OLD TITLE] to/as/into/with [NEW TITLE]"
        m = re.match(
            r'^\s*(?:please\s+)?rename\s+(?:the\s+chart\s+(?:named|called|titled)\s+)?(.+?)\s+(to|as|into|with)\s+["\']?(.+?)["\']?[.!?]?$',
            s,
            re.IGNORECASE,
        )
        if m and m.group(1).strip() and m.group(3).strip():
            new_raw = m.group(3).strip()
            if m.group(2).lower() == "with":
                new_raw = re.sub(r"^the\s+", "", new_raw, flags=re.IGNORECASE)
            return m.group(1).strip(), cls._clean_extracted_title(new_raw, available_cols)

        # E. Direct pronoun "Rename it <New Title>"
        m = re.match(
            r'^\s*(?:please\s+)?rename\s+(it|this(?:\s+chart)?|that(?:\s+chart)?|the\s+chart)\s+(?!to\b|as\b|into\b|with\b)["\']?(.+?)["\']?[.!?]?$',
            s,
            re.IGNORECASE,
        )
        if m and m.group(2).strip():
            return m.group(1).strip(), cls._clean_extracted_title(m.group(2), available_cols)

        return None, None

    @classmethod
    def _parse_chart_modification(
        cls,
        text: str,
        text_lower: str,
        lang: str,
        session: SessionData,
        available_cols: List[Any],
        extracted_chart_type: str,
        chart_token: Optional[str],
        top_n: Optional[int],
        sort_order: Optional[str],
        metric_col_meta: Any,
        cat_col_meta: Any,
        target_info: Optional[Dict[str, Any]] = None,
    ) -> Optional[Dict[str, Any]]:
        has_charts = len(session.charts) > 0
        if target_info is None:
            target_info = context_service.resolve_target_chart_detailed(text, session)

        target_chart = target_info.get("chart")
        is_ref = bool(target_info.get("is_ref"))
        match_type = target_info.get("match_type", "none")
        matched_span = target_info.get("matched_span")
        explicit_named_target = match_type in ("exact", "case_insensitive", "normalized", "fuzzy", "id", "ordinal")

        # Strip resolved target chart title so operation extraction never collides with old title words
        op_text = context_service.strip_target_reference(text, target_chart, matched_span) if explicit_named_target else text
        op_norm = normalization_service.normalize(op_text, available_cols, has_chart_context=has_charts)["normalized_text"] or op_text
        op_lower = op_norm.lower()
        op_chart_type, op_chart_token = language_service.extract_chart_type(op_norm)
        op_top_n, _ = language_service.extract_top_n(op_norm)
        effective_top_n = op_top_n if op_top_n is not None else top_n
        effective_chart_type = op_chart_type if explicit_named_target else extracted_chart_type
        effective_chart_token = op_chart_token if explicit_named_target else chart_token

        has_explicit_create_verb = any(
            w in op_lower for w in [
                "create ", "generate ", "draw ", "plot ", "new chart",
                "banav", "banao", "banva", "tayar kara", "dikhao", "dakhva", "dakhav",
                "दिखाओ", "दाखवा", "बनाओ", "बनवा", "तयार करा",
            ]
        )
        has_change_verb = any(
            w in op_lower
            for w in [
                "change", "convert", "switch", "modify", "update", "replace",
                "adjust", "fix", "improve", "rename", "badlo", "badla", "badal", "madhe badal",
                "mein badlo", "parivartan", "बदल", "मध्ये बदल", "बदलो", "बदला",
                "make it", "make this", "make the chart", "turn it", "turn this",
            ]
        ) or (
            (explicit_named_target or is_ref)
            and bool(re.search(r"\bmake\b", op_lower))
            and (effective_chart_token is not None or "horizontal" in op_lower)
        )
        has_quality_complaint = any(
            w in op_lower
            for w in [
                "not looking good", "doesn't look good", "doesnt look good", "looks bad",
                "looks crowded", "confusing", "make it better", "improve", "not readable",
                "hard to read", "crowded", "cluttered", "messy",
            ]
        )
        word_tokens_pre = set(re.findall(r'\b\w+\b', op_lower))
        has_overlap_or_layout = (
            any(
                w in op_lower
                for w in [
                    "overlap", "overlapping", "rotate", "readable", "spacing", "margin",
                    "chart width", "wider", "full width", "chart height", "taller",
                    "data label", "data labels", "show value", "hide value",
                    "axis label", "axis labels", "tick label", "title center", "center title",
                    "category labels", "category names", "adjust the chart", "adjust the layout",
                    "adjust the category", "fix them", "fix the labels", "fix label",
                ]
            )
            or bool(word_tokens_pre & {
                "motha", "enlarge", "shrink", "chota", "bigger", "smaller", "compact",
                "resize", "bada", "legend", "align", "center", "color", "colour",
            })
            or any(w in op_lower for w in ["मोठा", "बडा", "छोटा"])
            or (
                (explicit_named_target or is_ref)
                and bool(word_tokens_pre & {"green", "blue", "indigo", "red", "orange", "purple", "teal"})
            )
        )
        has_sort_cue = any(
            w in op_lower
            for w in [
                "sort", "descending", "ascending", "highest to lowest",
                "lowest to highest", "high to low", "low to high",
            ]
        )
        has_layout_alignment_or_color = (
            any(w in op_lower for w in ["align", "overlap", "center title", "title center", "align left", "align right"])
            or bool(word_tokens_pre & {"center", "left", "right"}) and any(w in op_lower for w in ["align", "title", "legend"]) and not any(w in op_lower for w in ["to ", "as ", "into ", "with ", "naav", "nav", "naam", "नाव", "नाम", "rename"])
        )
        extracted_old_title_preview, extracted_new_title_preview = cls._extract_rename_parts(text, available_cols)
        has_title_cue = (
            extracted_new_title_preview is not None
            or any(
                (w in text.lower() or w in op_lower)
                if any(ord(ch) > 127 for ch in w)
                else bool(re.search(r"\b" + re.escape(w) + r"\b", text.lower()) or re.search(r"\b" + re.escape(w) + r"\b", op_lower))
                for w in ["title", "rename", "name", "नाव", "नाम", "naav", "nav", "naam"]
            )
        ) and not has_layout_alignment_or_color
        _, op_agg_tok = language_service.extract_aggregation(op_norm)
        has_agg_cue = any(
            w in op_lower
            for w in ["aggregation", "aggregate", "from sum", "from count", "from avg", "from average", "instead of sum", "instead of count", "instead of avg", "instead of median", "use average", "use sum", "use count", "use min", "use max", "use median"]
        ) or (
            (has_change_verb or ((explicit_named_target or is_ref) and bool(word_tokens_pre & {"kar", "kara", "karo", "set", "use", "switch", "badal", "badlo"})))
            and bool(op_agg_tok or any(w in word_tokens_pre for w in ["sum", "count", "average", "avg", "min", "max", "median"]))
            and not effective_chart_token
            and not ("only" in word_tokens_pre or effective_top_n is not None)
        )
        has_limit_cue = (
            has_charts
            and (
                (effective_top_n is not None and (explicit_named_target or any(w in op_lower for w in ["only", "limit", "reduce", "fewer", "categories", "it", "this chart", "that chart", "same chart", "show the top", "bottom", "lowest"])))
                or any(w in op_lower for w in ["reduce the number of categories", "fewer categories", "reduce categories"])
            )
            and (explicit_named_target or not has_explicit_create_verb)
        )
        has_axis_or_group_cue = (
            any(
                w in op_lower
                for w in [
                    "replace ", "instead of", "x axis", "x-axis", "y axis", "y-axis",
                    "grouping", "group by", "metric to", "use ",
                    "chya aivaji", "cha aivaji", "chyavaji", "aivaji", "ऐवजी", "ठिकाणी",
                    "बदले", "ki jagah", "ke badle", "जगह", "remove metric", "clear metric",
                ]
            )
            or (bool(re.search(r"^\s*group\b", op_lower)) and " by " in op_lower)
        ) and not (has_explicit_create_verb and not explicit_named_target)

        has_any_mod_cue = any([
            has_title_cue,
            has_overlap_or_layout,
            has_agg_cue,
            has_sort_cue,
            has_limit_cue,
            has_axis_or_group_cue,
            has_change_verb and (effective_chart_token is not None or is_ref or has_quality_complaint),
            has_quality_complaint,
        ])

        # Check if this is a title-change command FIRST so words in the NEW title never bias target resolution
        has_title_cue_raw = has_title_cue and not has_overlap_or_layout
        if has_title_cue_raw and match_type in ("fuzzy", "ambiguous", "none"):
            m_split_new = re.search(
                r'(?:चे\s+नाव|चं\s+नाव|च\s+नाव|चा\s+नाव|का\s+नाम|ch[ae]?\s+naa?v|k[aei]?\s+naam|ch[aei]?\s+title|\bto\s+|\bas\s+|\binto\s+|\bwith\s+|\bsobt\s+|\bsobat\s+|सोबत|\brename\s+(?:it|this(?:\s+chart)?|that(?:\s+chart)?|the\s+chart)\s+)(.+)$',
                text.strip(),
                re.IGNORECASE,
            )
            if m_split_new:
                prefix_only = text[: m_split_new.start(1)].strip()
                prefix_info = context_service.resolve_target_chart_detailed(prefix_only, session)
                if prefix_info.get("chart") is not None or prefix_info.get("match_type") == "ambiguous":
                    target_info = prefix_info
                    target_chart = prefix_info.get("chart")
                    is_ref = bool(prefix_info.get("is_ref"))
                    match_type = prefix_info.get("match_type", "none")
                    matched_span = prefix_info.get("matched_span")
                    explicit_named_target = match_type in ("exact", "case_insensitive", "normalized", "fuzzy", "id", "ordinal")
                    op_text = context_service.strip_target_reference(text, target_chart, matched_span) if explicit_named_target else text
                    op_norm = normalization_service.normalize(op_text, available_cols, has_chart_context=has_charts)["normalized_text"] or op_text
                    op_lower = op_norm.lower()

        # Ambiguous multiple chart matches (never guess arbitrarily!)
        if match_type == "ambiguous" and has_any_mod_cue and not (has_explicit_create_verb and not has_change_verb):
            cands = target_info.get("ambiguous_candidates") or []
            opts = [f"{c.title} (ID: {c.id})" for c in cands]
            clar = ClarificationQuestion(
                question="Multiple charts match that name. Which chart would you like to modify?",
                parameter_needed="target_chart",
                options=opts,
                original_intent="CHART_MODIFY",
                partial_entities={"raw_command": text},
            )
            session.pending_clarification = clar
            return {"intent": "AMBIGUOUS", "language": lang, "clarification": clar}

        # Helper to return resolved chart ONLY when safe (explicit target, pronoun/implicit ref, or single chart)
        def _safe_tc() -> Optional[ChartConfig]:
            if target_chart is not None:
                return target_chart
            if has_charts and is_ref:
                return session.charts[-1]
            return None

        # 1. Title Update (handles English, Hindi, Hinglish, Roman Marathi & Devanagari renaming patterns)
        if has_title_cue and (not has_overlap_or_layout or extracted_new_title_preview is not None):
            old_cand, new_title = extracted_old_title_preview, extracted_new_title_preview
            if old_cand is None and new_title is None:
                old_cand, new_title = cls._extract_rename_parts(text, available_cols)

            pronoun_targets = {
                "", "it", "its", "this", "that", "this chart", "that chart",
                "the chart", "this chart's", "that chart's", "current chart",
                "या chart", "या चार्ट", "हा chart", "हा चार्ट", "त्या chart", "त्या चार्ट",
                "इस chart", "इस चार्ट",
            }
            tc: Optional[ChartConfig] = None

            if match_type == "id" and target_chart is not None:
                # Honor explicit ID / clarification-selected target chart directly
                tc = target_chart
            elif old_cand is not None:
                old_cand_l = old_cand.strip().lower()
                if old_cand_l in pronoun_targets:
                    tc = _safe_tc()
                else:
                    # Resolve strictly against existing chart titles/IDs using ONLY the old-title segment
                    cand_info = context_service.resolve_target_chart_detailed(old_cand, session)
                    if cand_info.get("match_type") in ("none", "single_default") and available_cols:
                        norm_old = normalization_service.normalize(
                            old_cand, available_cols, has_chart_context=True
                        )["normalized_text"]
                        if norm_old and norm_old != old_cand_l:
                            cand_info_norm = context_service.resolve_target_chart_detailed(norm_old, session)
                            if cand_info_norm.get("match_type") not in ("none", "single_default"):
                                cand_info = cand_info_norm

                    c_mtype = cand_info.get("match_type", "none")
                    if c_mtype == "ambiguous":
                        cands = cand_info.get("ambiguous_candidates") or []
                        opts = [f"{c.title} (ID: {c.id})" for c in cands]
                        clar = ClarificationQuestion(
                            question="Multiple charts match that name. Which chart would you like to rename?",
                            parameter_needed="target_chart",
                            options=opts,
                            original_intent="CHART_MODIFY",
                            partial_entities={"raw_command": text},
                        )
                        session.pending_clarification = clar
                        return {"intent": "AMBIGUOUS", "language": lang, "clarification": clar}
                    if c_mtype in ("exact", "case_insensitive", "normalized", "fuzzy", "id", "ordinal"):
                        tc = cand_info.get("chart")
                    elif has_charts:
                        opts = [f"{c.title} (ID: {c.id})" for c in session.charts]
                        clar = ClarificationQuestion(
                            question=f"Could not find a chart matching '{old_cand}'. Which existing chart would you like to rename?",
                            parameter_needed="target_chart",
                            options=opts,
                            original_intent="CHART_MODIFY",
                            partial_entities={"raw_command": text},
                        )
                        session.pending_clarification = clar
                        return {"intent": "AMBIGUOUS", "language": lang, "clarification": clar}
            else:
                tc = _safe_tc()

            if not has_charts:
                return cls._build_modify_payload(lang, None, "UPDATE_CHART_TITLE", {}, text)

            if tc is None:
                opts = [f"{c.title} (ID: {c.id})" for c in session.charts]
                clar = ClarificationQuestion(
                    question="Which chart would you like to rename?",
                    parameter_needed="target_chart",
                    options=opts,
                    original_intent="CHART_MODIFY",
                    partial_entities={"raw_command": text},
                )
                session.pending_clarification = clar
                return {"intent": "AMBIGUOUS", "language": lang, "clarification": clar}

            # Fallback regex on stripped op_text ONLY if structured full-sentence extraction missed new_title
            if not new_title:
                op_clean = context_service.strip_target_reference(text, tc, matched_span).strip()
                m_fallback = re.search(
                    r'(?:चे\s+नाव|च\s+नाव|चा\s+नाव|का\s+नाम|ch[ae]?\s+naa?v|k[aei]?\s+naam|title|name|rename)'
                    r'(?:\s+(?:of|change\s+kar(?:a|o)?|badal(?:un|ke|kar)?|badlo|badla))?'
                    r'\s*(?:to|as|into|with|karun|ke)?\s*[,:\-]?\s*["\']?(.+?)["\']?[.!?]?$',
                    op_clean,
                    re.IGNORECASE,
                )
                if m_fallback and m_fallback.group(1).strip():
                    cand = cls._clean_extracted_title(m_fallback.group(1), available_cols)
                    if cand and cand.lower() != tc.title.lower():
                        new_title = cand

            if new_title:
                return cls._build_modify_payload(
                    lang, tc, "UPDATE_CHART_TITLE", {"title": new_title, "new_title": new_title}, text
                )

            clar = ClarificationQuestion(
                question=f"What new title would you like for '{tc.title}'?",
                parameter_needed="chart_title",
                options=[],
                original_intent="CHART_MODIFY",
                partial_entities={"target_chart_id": tc.id, "raw_command": text},
            )
            session.pending_clarification = clar
            return {"intent": "AMBIGUOUS", "language": lang, "clarification": clar}

        # 2. Appearance, Label Rotation, Resize, Legend, Data Labels, Alignment & Color
        if has_overlap_or_layout:
            tc = _safe_tc()
            params: Dict[str, Any] = {}
            is_layout_only = False
            if any(w in word_tokens_pre for w in ["motha", "enlarge", "bigger", "larger", "expand"]) or any(w in op_lower for w in ["wider", "width", "full width", "मोठा", "बडा"]):
                params["width"] = "full"
                params["height"] = 440
                is_layout_only = True
            if any(w in word_tokens_pre for w in ["shrink", "chota", "smaller", "compact"]) or "छोटा" in op_lower:
                params["width"] = "half"
                params["height"] = 320
                is_layout_only = True
            if any(w in op_lower for w in ["taller", "height"]):
                params["height"] = 440
                is_layout_only = True
            if any(w in op_lower for w in ["spacing", "margin", "layout", "readable"]):
                params["adjust_spacing"] = True
                is_layout_only = True
            if any(w in op_lower for w in ["title", "name"]) and any(w in op_lower for w in ["overlap", "spacing", "adjust"]):
                params["fix_title_overlap"] = True
            if any(w in op_lower for w in ["center", "align center", "title center"]):
                params["title_align"] = "center"
                is_layout_only = True
            elif "align left" in op_lower:
                params["title_align"] = "left"
                is_layout_only = True
            elif "align right" in op_lower:
                params["title_align"] = "right"
                is_layout_only = True
            if "legend" in op_lower:
                is_layout_only = True
                hide_legend = bool(re.search(r'(?:hide|remove|disable)\s+(?:the\s+)?legend|\blegend\s+(?:off|hide|hidden)\b', op_lower))
                if hide_legend:
                    params["show_legend"] = False
                elif "bottom" in op_lower:
                    params["legend_position"] = "bottom"
                    params["show_legend"] = True
                elif "right" in op_lower:
                    params["legend_position"] = "right"
                    params["show_legend"] = True
                elif "left" in op_lower:
                    params["legend_position"] = "left"
                    params["show_legend"] = True
                else:
                    params["show_legend"] = True
            if any(w in op_lower for w in ["data label", "data labels", "show value", "hide value"]):
                is_layout_only = True
                hide_dl = bool(re.search(r'(?:hide|remove|disable)\s+(?:the\s+)?(?:data\s+labels?|values?)|(?:data\s+labels?|values?)\s+(?:off|hide|hidden)\b', op_lower))
                params["show_data_labels"] = not hide_dl
            if any(w in op_lower for w in ["axis label", "axis labels", "tick label"]):
                hide_ax = bool(re.search(r'(?:hide|remove|disable)\s+(?:the\s+)?(?:axis|tick)\s+labels?|(?:axis|tick)\s+labels?\s+(?:off|hide|hidden)\b', op_lower))
                if hide_ax:
                    params["show_axis_labels"] = False
                    is_layout_only = True
                elif re.search(r'(?:show|enable|display)\s+(?:the\s+)?(?:axis|tick)\s+labels?|(?:axis|tick)\s+labels?\s+on\b', op_lower):
                    params["show_axis_labels"] = True
                    is_layout_only = True
            color_map = {
                "green": "#10b981", "blue": "#3b82f6", "indigo": "#4f46e5",
                "red": "#ef4444", "orange": "#f97316", "purple": "#8b5cf6", "teal": "#14b8a6",
            }
            for cname, chex in color_map.items():
                if re.search(r"\b" + cname + r"\b", op_lower):
                    params["color"] = chex
                    is_layout_only = True
                    break
            if any(w in op_lower for w in ["overlap", "overlapping", "rotate", "category label", "category name", "fix them", "fix the label", "fix label"]) or (
                "label" in op_lower and not any(k in params for k in ("show_data_labels", "show_axis_labels"))
            ):
                params["fix_label_overlap"] = True
                params["rotate_labels"] = True

            op = "FIX_LABEL_OVERLAP" if params.get("fix_label_overlap") else "ADJUST_CHART_LAYOUT"
            if is_layout_only and not params.get("fix_label_overlap"):
                op = "ADJUST_CHART_LAYOUT"
            return cls._build_modify_payload(lang, tc, op, params, text)

        # 3. Aggregation Change (sum, avg, count, min, max, median; supports "<chart> cha average kar")
        if has_agg_cue:
            tc = _safe_tc()
            target_phrase = op_lower
            m_instead = re.search(r'(?:use|switch to|change to)\s+([a-z\s]+?)\s+instead\s+of', op_lower)
            m_to = re.search(r'(?:to|into)\s+(?:use\s+)?([a-z\s]+)$', op_lower.rstrip(".!? "))
            if m_instead:
                target_phrase = m_instead.group(1)
            elif m_to:
                target_phrase = m_to.group(1)
            new_agg, agg_tok = language_service.extract_aggregation(target_phrase)
            if agg_tok:
                return cls._build_modify_payload(
                    lang, tc, "CHANGE_AGGREGATION", {"aggregation": new_agg}, text
                )

        # 4. Sorting Change (ascending/descending)
        if has_sort_cue and has_charts:
            tc = _safe_tc()
            s_order = "asc" if any(w in op_lower for w in ["asc", "ascending", "lowest to highest", "low to high", "smallest", "increasing"]) else "desc"
            return cls._build_modify_payload(
                lang, tc, "CHANGE_SORTING", {"sort_order": s_order}, text
            )

        # 5. Limit Categories (Top N & Bottom N)
        if has_limit_cue:
            tc = _safe_tc()
            limit_n = effective_top_n or 5
            if "reduce" in op_lower or "fewer" in op_lower:
                limit_n = min(tc.top_n - 2, 8) if (tc and tc.top_n and tc.top_n > 3) else 8
            _, top_dir = language_service.extract_top_n(op_norm)
            limit_params: Dict[str, Any] = {"top_n": limit_n}
            if top_dir in ("asc", "desc"):
                limit_params["sort_order"] = top_dir
            return cls._build_modify_payload(
                lang, tc, "LIMIT_CATEGORIES", limit_params, text
            )

        # 6. Grouping / Axis / Metric Replacement (supports English + Marathi "X chya aivaji Y ghe" + invalid column error)
        op_cat = validation_service.find_best_matching_column(op_norm, available_cols, preferred_dtype="categorical")
        op_num = validation_service.find_best_matching_column(op_norm, available_cols, preferred_dtype="numeric")
        if has_charts and (has_axis_or_group_cue or (has_change_verb and not has_quality_complaint and (op_cat or op_num) and not effective_chart_token)):
            tc = _safe_tc()
            if tc is None:
                return cls._build_modify_payload(lang, None, "CHANGE_GROUPING", {}, text)

            if any(w in op_lower for w in ["remove metric", "clear metric", "remove y axis", "remove y-axis"]):
                return cls._build_modify_payload(
                    lang, tc, "CHANGE_Y_AXIS", {"clear_y_col": True, "aggregation": "count"}, text
                )

            target_segment = op_norm
            old_col_mentioned: Optional[str] = None
            m_aivaji = re.search(
                r'([A-Za-z0-9_ ]+?)\s+(?:ch[iy]?a\s+aivaji|chyavaji|aivaji|च्या\s+ऐवजी|च्या\s+ठिकाणी|की\s+जगह|के\s+बदले|ki\s+jagah|ke\s+badle)\s+(.+?)(?:\s+(?:ghe|ghya|ghyava|lo|le|use(?:\s+kar)?|घे|घ्या|लो))?[.!?]?$',
                op_norm,
                re.IGNORECASE,
            )
            m_replace = re.search(r'replace\s+(.+?)\s+(?:with|by|to)\s+(.+)', op_norm, re.IGNORECASE)
            m_instead = re.search(r'(?:use|show|put|set)\s+(.+?)\s+instead\s+of\s+(.+)', op_norm, re.IGNORECASE)
            m_axis_to = re.search(r'(?:x[\s-]?axis|y[\s-]?axis|grouping|group(?:\s+by)?|metric)\s+(?:to|as|by)\s+(.+)', op_norm, re.IGNORECASE)

            if m_aivaji:
                old_col_mentioned = m_aivaji.group(1).strip()
                target_segment = m_aivaji.group(2).strip()
            elif m_replace:
                old_col_mentioned = m_replace.group(1).strip()
                target_segment = m_replace.group(2).strip()
            elif m_instead:
                target_segment = m_instead.group(1).strip()
                old_col_mentioned = m_instead.group(2).strip()
            elif m_axis_to:
                target_segment = m_axis_to.group(1).strip()

            new_cat = validation_service.find_best_matching_column(target_segment, available_cols, preferred_dtype="categorical")
            new_num = validation_service.find_best_matching_column(target_segment, available_cols, preferred_dtype="numeric")
            new_date = validation_service.get_date_column(available_cols) if any(w in target_segment.lower() for w in ["date", "month", "year", "time"]) else None

            if any(w in op_lower for w in ["x axis", "x-axis"]):
                x_target = new_cat or new_date or new_num
                if x_target:
                    return cls._build_modify_payload(
                        lang, tc, "CHANGE_X_AXIS", {"x_col": x_target.name, "group_by": x_target.name}, text
                    )
                if m_axis_to:
                    return cls._build_modify_payload(
                        lang, tc, "CHANGE_X_AXIS", {"invalid_column": target_segment.strip(" .!?")}, text
                    )
            if any(w in op_lower for w in ["y axis", "y-axis", "metric"]):
                y_target = new_num or new_cat
                if y_target:
                    return cls._build_modify_payload(
                        lang, tc, "CHANGE_Y_AXIS", {"y_col": y_target.name, "metric": y_target.name}, text
                    )
                if m_axis_to:
                    return cls._build_modify_payload(
                        lang, tc, "CHANGE_Y_AXIS", {"invalid_column": target_segment.strip(" .!?")}, text
                    )

            # Determine if replacing numeric Y vs categorical X based on old column or new column type
            old_num = validation_service.find_best_matching_column(old_col_mentioned, available_cols, preferred_dtype="numeric") if old_col_mentioned else None
            old_cat = validation_service.find_best_matching_column(old_col_mentioned, available_cols, preferred_dtype="categorical") if old_col_mentioned else None

            params = {}
            op = "CHANGE_GROUPING"
            single_axis_swap = bool(m_aivaji or m_replace or m_instead)
            if old_num or (single_axis_swap and new_num and not new_cat):
                if new_num:
                    params["metric"] = new_num.name
                    op = "CHANGE_METRIC"
            elif old_cat and not new_num:
                if new_cat or new_date:
                    params["group_by"] = (new_cat or new_date).name
                    op = "CHANGE_GROUPING"
            else:
                if (new_cat or new_date) and (new_cat or new_date).name != tc.x_col:
                    params["group_by"] = (new_cat or new_date).name
                if new_num and new_num.name != tc.y_col:
                    params["metric"] = new_num.name
                    if "group_by" not in params:
                        op = "CHANGE_METRIC"

            if params:
                return cls._build_modify_payload(lang, tc, op, params, text)

            # User explicitly requested a column replacement phrase, but the target column does not exist
            if m_aivaji or m_replace or m_axis_to:
                return cls._build_modify_payload(
                    lang, tc, "CHANGE_GROUPING", {"invalid_column": target_segment.strip(" .!?")}, text
                )

        # 7. Chart Type Modification (e.g. "Change Distribution of Item to a pie chart", "Distribution of Item cha chart pie chart kar")
        word_tokens = set(re.findall(r'\b\w+\b', op_lower))
        is_followup_kar = (
            has_charts
            and bool(effective_chart_token)
            and (op_cat is None and op_num is None)
            and bool(word_tokens & {"kar", "kara", "karo"})
            and (
                explicit_named_target
                or any(w in op_lower for w in ["ata", "आता", "chart la", "चार्ट ला", "cha chart", "madhe", "मध्ये"])
                or is_ref
            )
        )
        if (has_change_verb and effective_chart_token) or is_followup_kar:
            tc = _safe_tc()
            return cls._build_modify_payload(
                lang, tc, "CHANGE_CHART_TYPE", {"chart_type": effective_chart_type}, text
            )

        # 8. Vague Chart Modification / Quality Complaint -> Inspect Chart & Ask Smart Clarification
        is_vague_modify = (
            has_quality_complaint
            or (
                has_change_verb
                and (
                    is_ref
                    or any(w in op_lower for w in ["this chart", "that chart", "the chart", "existing chart", "visualization", "change it", "modify it", "replace it"])
                )
            )
        )
        if is_vague_modify:
            tc = _safe_tc()
            if not has_charts or tc is None:
                return cls._build_modify_payload(lang, None, "SUGGEST_IMPROVEMENT", {}, text)

            tc = target_chart or session.charts[-1]
            x_meta = next((c for c in available_cols if c.name == tc.x_col), None)
            alternatives = validation_service.get_meaningful_categorical_columns(
                available_cols, exclude_col=tc.x_col
            )
            metric_label = tc.y_col or "data"
            options: List[str] = [f"{metric_label} by {col.name}" for col in alternatives[:3]]
            if tc.x_col and x_meta and x_meta.unique_count > 12:
                options.append("Show top 10")
            elif tc.chart_type != "horizontal_bar":
                options.append("Horizontal bar")

            if x_meta and (validation_service.is_identifier_column(x_meta) or x_meta.unique_count > 25):
                alt_text = " or ".join(options[:2]) if len(options) >= 2 else (options[0] if options else "another grouping")
                question = (
                    f"The current chart groups {metric_label} by {tc.x_col} ({x_meta.unique_count} distinct values), "
                    f"which creates too many categories. Would you like me to change it to {alt_text}, or limit to Top 10?"
                )
            else:
                alt_text = ", ".join(options[:3]) if options else "a different chart type or grouping"
                question = (
                    f"How would you like to improve '{tc.title}'? You can switch to {alt_text}, change the chart type, or fix label spacing."
                )

            clar = ClarificationQuestion(
                question=question,
                parameter_needed="improvement_choice",
                options=options,
                original_intent="CHART_MODIFY",
                partial_entities={"target_chart_id": tc.id, "raw_command": text},
            )
            session.pending_clarification = clar
            return {"intent": "AMBIGUOUS", "language": lang, "clarification": clar}

        return None

intent_service = IntentService()

