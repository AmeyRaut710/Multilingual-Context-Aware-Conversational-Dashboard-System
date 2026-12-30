from typing import Optional, List, Dict, Any, Tuple
import re
from app.models.schemas import ClarificationQuestion, ChartConfig
from app.services.session_service import SessionData
from app.services.language_service import language_service

class AmbiguityService:
    @classmethod
    def check_chart_modification_ambiguity(cls, text: str, session: SessionData) -> Optional[ClarificationQuestion]:
        """
        Detects if user wants to modify/delete a chart, but multiple exist and it's unclear which one.
        """
        charts = session.charts
        if not charts:
            return None

        text_lower = text.lower()

        # Explicit pronouns or ordinals resolve unambiguously in ContextService
        has_clear_ref = any(
            w in text_lower
            for w in [
                "it", "first", "1st", "second", "2nd", "third", "3rd", "last", "latest",
                "previous chart", "last chart", "pahila", "pehla", "dusra", "tisra",
                "पहिला", "पहला", "दूसरा", "शेवटचा",
            ]
        )
        if has_clear_ref or session.selected_chart_id or len(charts) == 1:
            return None

        is_generic_target = any(
            w in text_lower
            for w in [
                "that chart", "the chart", "a chart", "change chart", "modify chart",
                "delete chart", "remove chart", "chart badla", "chart hatao", "chart kadha"
            ]
        )
        mentions_specific_chart = any(
            c.title.lower() in text_lower
            or (c.y_col and c.y_col.lower() in text_lower)
            or (c.x_col and (c.x_col.lower() in text_lower or c.x_col.lower().replace("_", " ") in text_lower))
            for c in charts
        )

        if is_generic_target and not mentions_specific_chart:
            is_delete = any(w in text_lower for w in ["delete", "remove", "hatao", "kadha"])
            chart_titles = [f"{c.title} (ID: {c.id})" for c in charts]
            return ClarificationQuestion(
                question="Which chart would you like to delete?" if is_delete else "Which chart would you like to modify?",
                parameter_needed="target_chart",
                options=chart_titles,
                original_intent="DELETE_CHART" if is_delete else "MODIFY_CHART",
                partial_entities={"raw_command": text}
            )

        return None

    @classmethod
    def check_metric_ambiguity(cls, text: str, session: SessionData, available_metrics: List[str]) -> Optional[ClarificationQuestion]:
        """
        Detects if command requests an operation like top N, aggregation, KPI, or chart without specifying any metric/column.
        """
        text_lower = text.lower().strip()
        clean_lower = text_lower.rstrip("?.! ")
        has_any_metric = any(m.lower() in text_lower for m in available_metrics)

        # Check if text asks for top N or bottom N without any metric
        # Skip if user is limiting categories on an existing chart (e.g. "Show only the top five")
        is_limit_existing = bool(session.charts) and any(
            w in text_lower
            for w in ["only", "limit", "reduce", "fewer", "categories", "it", "this chart", "that chart", "same chart"]
        )
        top_n, sort_order = language_service.extract_top_n(text)
        has_top_n = (top_n is not None) or any(w in text_lower for w in ["sabse jyada", "sarvat jast"])
        if has_top_n and not is_limit_existing and not has_any_metric and not any(
            syn in text_lower
            for syn in ["revenue", "sales", "profit", "quantity", "discount", "vikri", "nafa", "सेल्स", "प्रॉफिट", "विक्री", "बिक्री", "नफा", "लाभ"]
        ):
            n_val = top_n or 5
            return ClarificationQuestion(
                question=f"Top {n_val} based on which metric: {', '.join(available_metrics[:4])}?",
                parameter_needed="metric_col",
                options=available_metrics[:5],
                original_intent="SHOW_TOP_N",
                partial_entities={"top_n": n_val, "sort_order": sort_order or "desc", "raw_command": text}
            )

        # Check if user gives an incomplete KPI/aggregation command without a metric
        incomplete_kpi_phrases = {
            "show total", "total dikhao", "ekun dakhva",
            "calculate average", "average dikhao", "ausat nikalo", "sarasari kadha",
            "create kpi", "create a kpi", "add kpi", "add a kpi", "make kpi", "make a kpi",
            "show kpi", "kpi banao", "kpi tayar kara",
        }
        if clean_lower in incomplete_kpi_phrases and not has_any_metric:
            return ClarificationQuestion(
                question="Which metric would you like to calculate for this KPI?",
                parameter_needed="metric_col",
                options=available_metrics[:5],
                original_intent="CREATE_KPI",
                partial_entities={"raw_command": text}
            )

        # Check if user gives a bare incomplete chart command (e.g., "create a chart", "create a bar chart")
        incomplete_chart_phrases = {
            "create chart", "create a chart", "make chart", "make a chart", "draw a chart",
            "create bar chart", "create a bar chart", "create line chart", "create a line chart",
            "create pie chart", "create a pie chart", "create histogram", "create a histogram",
            "chart banao", "bar chart banao", "histogram banao", "histogram tayar kara",
            "line chart banao", "chart tayar kara", "chart dikhao", "chart dakhva",
        }
        if clean_lower in incomplete_chart_phrases and available_metrics:
            chart_type = (
                "histogram" if "histogram" in clean_lower
                else ("pie" if "pie" in clean_lower else ("line" if "line" in clean_lower else "bar"))
            )
            return ClarificationQuestion(
                question=f"Which metric would you like to plot in this {chart_type} chart?",
                parameter_needed="metric_col",
                options=available_metrics[:5],
                original_intent="CREATE_CHART",
                partial_entities={"chart_type": chart_type, "raw_command": text}
            )

        return None

    @classmethod
    def resolve_clarification(cls, session: SessionData, answer: str) -> Tuple[str, Dict[str, Any]]:
        """
        Merges clarification response into pending command.
        """
        pending = session.pending_clarification
        if not pending:
            return "", {}

        answer_clean = answer.strip()
        ans_lower = answer_clean.lower()
        option_lowers = {o.lower() for o in (pending.options or [])}

        # Escape hatch: if the user abandoned a pending clarification and spoke a brand-new full command,
        # clear the stale clarification and let IntentService parse the new command normally.
        is_explicit_rename_cmd = bool(
            re.search(
                r'\b(?:rename|change\s+(?:the\s+)?(?:chart\s+)?(?:name|title)|update\s+(?:the\s+)?(?:chart\s+)?(?:name|title)|ch[ae]?\s+naa?v|k[aei]?\s+naam|चे\s+नाव|का\s+नाम)\b',
                ans_lower,
            )
        )
        if is_explicit_rename_cmd:
            if pending.parameter_needed != "target_chart":
                session.pending_clarification = None
                return "", {}
            # Even for target_chart, if user typed/spoke a complete different rename command, parse it fresh
            if not any(c.id.lower() in ans_lower or (c.title and c.title.lower() in ans_lower) for c in (session.charts or [])):
                pass
            else:
                session.pending_clarification = None
                return "", {}

        if (
            pending.parameter_needed in ("target_chart", "metric_col", "group_by", "category_col", "chart_type", "missing_metric_choice", "improvement_choice")
            and ans_lower not in option_lowers
        ):
            new_cmd_markers = [
                "chart", "graph", "kpi", "filter", "slicer", "banao", "banav", "dikhao", "dakhva", "dakhav",
                "tayar", "kara", "banva", "create", "make", "show", "add", "change", "modify", "display",
                "generate", "delete", "remove", "pahije", "rename", "title", "name",
                "चार्ट", "फिल्टर", "स्लाइसर", "बनाओ", "दिखाओ", "दाखवा", "करा",
                "बनुम", "बनवून", "पाहिजे", "पायजे", "वाईजे", "दिस्पले", "डिस्प्ले",
            ]
            has_new_action = any(
                v in ans_lower
                for v in ["create ", "rename ", "change ", "delete ", "remove ", "filter ", "sort ", "add slicer", "export ", "banao", "banva"]
            )
            if (
                pending.parameter_needed != "target_chart" and (any(m in ans_lower for m in new_cmd_markers) or len(answer_clean.split()) > 4)
            ) or (
                pending.parameter_needed == "target_chart" and has_new_action and not any(c.id.lower() in ans_lower for c in (session.charts or []))
            ):
                session.pending_clarification = None
                return "", {}

        merged_entities = dict(pending.partial_entities)
        available_cols = session.dataset_meta.columns if session.dataset_meta else []
        from app.services.validation_service import validation_service

        if pending.parameter_needed == "target_chart":
            # Extract chart ID if present in options like "Title (ID: chart_1)"
            target_id = None
            for chart in session.charts:
                if chart.id.lower() in answer_clean.lower() or chart.title.lower() in answer_clean.lower():
                    target_id = chart.id
                    break
            chosen_id = target_id or (session.charts[0].id if session.charts else None)
            if chosen_id:
                session.selected_chart_id = chosen_id
            merged_entities["target_chart_id"] = chosen_id
            merged_entities["replay_raw_command"] = True
        elif pending.parameter_needed == "missing_metric_choice":
            if "count" in ans_lower or "record" in ans_lower or "संख्या" in ans_lower:
                merged_entities["metric_col"] = None
                merged_entities["y_col"] = None
                merged_entities["agg"] = "count"
            else:
                matched_num = validation_service.find_best_matching_column(
                    answer_clean, available_cols, preferred_dtype="numeric"
                ) or validation_service.find_best_matching_column(answer_clean, available_cols)
                if matched_num:
                    merged_entities["metric_col"] = matched_num.name
                    merged_entities["y_col"] = matched_num.name
                    merged_entities.setdefault("agg", "sum")
                else:
                    session.pending_clarification = None
                    return "", {}
        elif pending.parameter_needed == "metric_col":
            matched_num = validation_service.find_best_matching_column(
                answer_clean, available_cols, preferred_dtype="numeric"
            ) or validation_service.find_best_matching_column(answer_clean, available_cols)
            if not matched_num:
                session.pending_clarification = None
                return "", {}
            merged_entities["metric_col"] = matched_num.name
        elif pending.parameter_needed == "group_by":
            matched_cat = validation_service.find_best_matching_column(
                answer_clean, available_cols, preferred_dtype="categorical"
            )
            matched_num = validation_service.find_best_matching_column(
                answer_clean, available_cols, preferred_dtype="numeric"
            )
            if matched_cat:
                merged_entities["x_col"] = matched_cat.name
                merged_entities.setdefault("agg", "count")
            elif matched_num:
                merged_entities["metric_col"] = matched_num.name
            else:
                # Never treat an unresolved full sentence as a column name
                session.pending_clarification = None
                return "", {}
        elif pending.parameter_needed == "chart_type":
            ct, tok = language_service.extract_chart_type(answer_clean)
            if not tok and ans_lower in ("bar", "pie", "line", "donut", "histogram"):
                ct = ans_lower
            merged_entities["chart_type"] = ct
        elif pending.parameter_needed == "category_col":
            matched_cat = validation_service.find_best_matching_column(
                answer_clean, available_cols, preferred_dtype="categorical"
            ) or validation_service.find_best_matching_column(answer_clean, available_cols)
            if not matched_cat:
                session.pending_clarification = None
                return "", {}
            merged_entities["columns"] = [matched_cat.name]
        elif pending.parameter_needed == "chart_title":
            merged_entities["operation"] = "UPDATE_CHART_TITLE"
            merged_entities["parameters"] = {"title": answer_clean}
        elif pending.parameter_needed == "improvement_choice":
            ans_lower = answer_clean.lower()
            target_id = merged_entities.get("target_chart_id")
            if "top" in ans_lower:
                n_val, _ = language_service.extract_top_n(answer_clean)
                merged_entities["operation"] = "LIMIT_CATEGORIES"
                merged_entities["parameters"] = {"top_n": n_val or 10}
            elif any(ct in ans_lower for ct in ["horizontal", "pie", "line", "bar", "donut"]):
                ct, _ = language_service.extract_chart_type(answer_clean)
                merged_entities["operation"] = "CHANGE_CHART_TYPE"
                merged_entities["parameters"] = {"chart_type": ct}
            else:
                # Match column name from answer like "Use Region" or "Sales by Category"
                available_cols = session.dataset_meta.columns if session.dataset_meta else []
                from app.services.validation_service import validation_service
                cat_match = validation_service.find_best_matching_column(
                    answer_clean, available_cols, preferred_dtype="categorical"
                )
                num_match = validation_service.find_best_matching_column(
                    answer_clean, available_cols, preferred_dtype="numeric"
                )
                params: Dict[str, Any] = {}
                if cat_match:
                    params["group_by"] = cat_match.name
                if num_match:
                    params["metric"] = num_match.name
                if not params and available_cols:
                    # Fallback exact/case-insensitive column match
                    for c in available_cols:
                        if c.name.lower() in ans_lower:
                            params["group_by"] = c.name
                            break
                merged_entities["operation"] = "CHANGE_GROUPING"
                merged_entities["parameters"] = params
            if target_id:
                merged_entities["target"] = {"chart_id": target_id}

        original_intent = pending.original_intent
        # Clear pending clarification
        session.pending_clarification = None
        return original_intent, merged_entities

ambiguity_service = AmbiguityService()

