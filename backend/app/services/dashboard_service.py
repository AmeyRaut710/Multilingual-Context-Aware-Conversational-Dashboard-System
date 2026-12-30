import uuid
import time
from typing import Dict, Any, Optional, List, Tuple
from app.models.schemas import (
    ChartConfig, KPIConfig, FilterItem, CommandResponse
)
from app.services.session_service import SessionData
from app.services.intent_service import intent_service
from app.services.language_service import language_service
from app.services.validation_service import validation_service
from app.services.visualization_service import visualization_service
from app.services.context_service import context_service
from app.services.speech_service import voice_logger

class DashboardService:
    @classmethod
    def recompute_all(cls, session: SessionData):
        """
        Recomputes all charts, KPIs, and cascading slicer options using the currently filtered DataFrame.
        """
        if session.df_working is None:
            return

        # 1. Update cascading/dependent filter options dynamically
        filter_col_indices = {f.column: idx for idx, f in enumerate(session.filters)}

        for flt in session.filters:
            col = flt.column
            if col not in session.df_working.columns:
                continue

            current_idx = filter_col_indices.get(col, 0)
            col_cardinality = session.df_working[col].nunique()

            # Build slice filtered by upstream/parent active filters
            temp_df = session.df_working.copy()
            for other_col, other_val in session.active_filters.items():
                if other_col == col:
                    continue
                if other_val is None or other_val == "" or other_val == [] or other_val == "All" or other_val == "all":
                    continue
                if other_col not in temp_df.columns:
                    continue

                # Upstream check: parent filters (earlier in list or lower cardinality) constrain child slicers
                other_idx = filter_col_indices.get(other_col, len(session.filters))
                other_cardinality = session.df_working[other_col].nunique()

                # If other_col is downstream (later in filter list and higher or equal cardinality), do not constrain parent options
                if other_idx > current_idx and other_cardinality >= col_cardinality:
                    continue

                if isinstance(other_val, list):
                    if len(other_val) > 0:
                        temp_df = temp_df[temp_df[other_col].astype(str).isin([str(v) for v in other_val])]
                elif isinstance(other_val, (list, tuple)) and len(other_val) == 2:
                    temp_df = temp_df[(temp_df[other_col] >= other_val[0]) & (temp_df[other_col] <= other_val[1])]
                else:
                    temp_df = temp_df[temp_df[other_col].astype(str) == str(other_val)]

            distinct_vals = temp_df[col].dropna().unique()
            try:
                sorted_vals = sorted(distinct_vals, key=lambda x: str(x).lower())
            except Exception:
                sorted_vals = list(distinct_vals)

            flt.options = [str(x) for x in sorted_vals if str(x).strip() != "" and str(x).lower() != "nan"]

            # If current selection values are not in available options, sanitize child selection
            if isinstance(flt.current_value, list):
                valid_items = [v for v in flt.current_value if v in flt.options]
                if len(valid_items) != len(flt.current_value):
                    flt.current_value = valid_items
                    session.active_filters[col] = valid_items
            elif isinstance(flt.current_value, str) and flt.current_value and flt.current_value not in ["All", "all"]:
                if flt.current_value not in flt.options:
                    flt.current_value = None
                    if col in session.active_filters:
                        del session.active_filters[col]

        # 2. Get filtered dataframe with all active filters applied
        filtered_df = session.get_filtered_df()

        # 3. Recompute KPIs
        for kpi in session.kpis:
            res = visualization_service.compute_kpi_value(filtered_df, kpi.metric_col, kpi.agg)
            kpi.value = res["value"]
            kpi.formatted_value = res["formatted_value"]
            kpi.prefix = res["prefix"]

        # 4. Recompute Charts (applying dashboard-wide filters PLUS each chart's own filter_conditions)
        for chart in session.charts:
            chart_df = cls._get_chart_filtered_df(session, chart)
            chart.plotly_spec = visualization_service.generate_chart_spec(
                df=chart_df,
                chart_type=chart.chart_type,
                x_col=chart.x_col,
                y_col=chart.y_col,
                color_col=chart.color_col,
                agg=chart.agg or "sum",
                top_n=chart.top_n,
                sort_order=chart.sort_order or "desc",
                time_group=chart.time_group,
                title=chart.title,
                layout_options=chart.layout_options,
            )

    @staticmethod
    def _get_chart_filtered_df(session: SessionData, chart: ChartConfig):
        df = session.get_filtered_df()
        if df is None or not chart.filter_conditions:
            return df
        work = df.copy()
        for cond in chart.filter_conditions:
            col = cond.get("column")
            vals = cond.get("values") or []
            if col and col in work.columns and len(vals) > 0:
                val_strs = {str(v).lower() for v in vals}
                work = work[work[col].astype(str).str.lower().isin(val_strs)]
        return work

    @staticmethod
    def _build_default_chart_title(
        chart_type: str,
        x_col: Optional[str],
        y_col: Optional[str],
        agg: str = "sum",
        top_n: Optional[int] = None,
        time_group: Optional[str] = None,
    ) -> str:
        top_str = f"Top {top_n} " if top_n else ""
        if chart_type == "histogram":
            return f"Distribution of {y_col or x_col or 'Data'}"
        if time_group and x_col:
            return f"{top_str}{agg.title()} of {y_col or 'Data'} by {time_group.title()}"
        if x_col and y_col:
            return f"{top_str}{agg.title()} of {y_col} by {x_col}"
        if x_col:
            return f"Distribution of {x_col}"
        if y_col:
            return f"Distribution of {y_col}"
        return f"{chart_type.title()} Chart"

    @classmethod
    def create_chart(cls, session: SessionData, chart_type: str, x_col: Optional[str], y_col: Optional[str],
                     agg: str = "sum", top_n: Optional[int] = None, sort_order: str = "desc", 
                     time_group: Optional[str] = None, title: Optional[str] = None) -> Tuple[bool, str, Optional[ChartConfig]]:
        
        cols = session.dataset_meta.columns if session.dataset_meta else []
        valid, err = validation_service.validate_chart_request(x_col, y_col, chart_type, agg, cols)
        if not valid:
            return False, err or "Invalid chart request.", None

        chart_id = f"chart_{uuid.uuid4().hex[:6]}"
        
        if not title:
            title = cls._build_default_chart_title(chart_type, x_col, y_col, agg, top_n, time_group)

        filtered_df = session.get_filtered_df()
        plotly_spec = visualization_service.generate_chart_spec(
            df=filtered_df,
            chart_type=chart_type,
            x_col=x_col,
            y_col=y_col,
            agg=agg,
            top_n=top_n,
            sort_order=sort_order,
            time_group=time_group,
            title=title
        )

        new_chart = ChartConfig(
            id=chart_id,
            title=title,
            chart_type=chart_type,
            x_col=x_col,
            y_col=y_col,
            agg=agg,
            top_n=top_n,
            sort_order=sort_order,
            time_group=time_group,
            orientation="horizontal" if chart_type == "horizontal_bar" else "vertical",
            plotly_spec=plotly_spec
        )

        session.charts.append(new_chart)
        session.last_modified_chart_id = chart_id
        session.selected_chart_id = chart_id
        return True, f"Successfully created {chart_type} chart: '{title}'.", new_chart

    @classmethod
    def create_kpi(cls, session: SessionData, metric_col: str, agg: str = "sum", title: Optional[str] = None) -> Tuple[bool, str, Optional[KPIConfig]]:
        cols = session.dataset_meta.columns if session.dataset_meta else []
        valid, err = validation_service.validate_kpi_request(metric_col, agg, cols)
        if not valid:
            return False, err or "Invalid KPI request.", None

        kpi_id = f"kpi_{uuid.uuid4().hex[:6]}"
        if not title:
            title = f"{agg.title()} {metric_col}"

        filtered_df = session.get_filtered_df()
        calc = visualization_service.compute_kpi_value(filtered_df, metric_col, agg)

        kpi = KPIConfig(
            id=kpi_id,
            title=title,
            metric_col=metric_col,
            agg=agg,
            value=calc["value"],
            formatted_value=calc["formatted_value"],
            prefix=calc["prefix"],
            suffix=calc["suffix"]
        )
        session.kpis.append(kpi)
        return True, f"Created KPI card for {title}: {kpi.prefix}{kpi.formatted_value}", kpi

    @classmethod
    def rename_chart(
        cls,
        session: SessionData,
        chart_id: str,
        new_title: str,
    ) -> Tuple[bool, str]:
        """
        Pure in-place chart title update: preserves chart ID, chart count,
        axes, aggregation, filters, and underlying plotted data without regenerating charts.
        """
        cleaned_title = (new_title or "").strip()
        if not cleaned_title:
            return False, "New chart title cannot be empty."

        chart = next((c for c in session.charts if c.id == chart_id), None)
        if not chart:
            return False, f"Chart with ID '{chart_id}' was not found."

        chart.title = cleaned_title
        chart.custom_title = True

        # Update Plotly layout title metadata in place without regenerating chart data
        spec = dict(chart.plotly_spec or {})
        layout = dict(spec.get("layout") or {})
        title_meta = layout.get("title")
        if isinstance(title_meta, dict):
            title_meta = {**title_meta, "text": cleaned_title}
        else:
            title_meta = {"text": cleaned_title}
        layout["title"] = title_meta
        spec["layout"] = layout
        chart.plotly_spec = spec

        session.charts = [
            chart if c.id == chart_id else c
            for c in session.charts
        ]
        session.last_modified_chart_id = chart_id
        session.selected_chart_id = chart_id
        return True, f"Updated chart title to '{chart.title}'."

    @classmethod
    def update_chart(
        cls,
        session: SessionData,
        chart_id: str,
        new_type: Optional[str] = None,
        new_title: Optional[str] = None,
        new_agg: Optional[str] = None,
        new_top_n: Optional[int] = None,
        new_x_col: Optional[str] = None,
        new_y_col: Optional[str] = None,
        new_sort_order: Optional[str] = None,
        new_width: Optional[str] = None,
        new_height: Optional[int] = None,
        layout_updates: Optional[Dict[str, Any]] = None,
        clear_y_col: bool = False,
        new_filter_conditions: Optional[List[Dict[str, Any]]] = None,
    ) -> Tuple[bool, str]:
        chart = next((c for c in session.charts if c.id == chart_id), None)
        if not chart:
            return False, f"Chart with ID '{chart_id}' was not found."

        # Capture previous default title before mutating so custom titles stay preserved when sorting/limiting
        prev_default_title = cls._build_default_chart_title(
            chart.chart_type,
            chart.x_col,
            chart.y_col,
            chart.agg or "sum",
            chart.top_n,
            chart.time_group,
        )

        # Validate candidate configuration BEFORE mutating the existing chart
        target_type = new_type or chart.chart_type
        target_x = new_x_col if new_x_col is not None else chart.x_col
        target_y = None if clear_y_col else (new_y_col if new_y_col is not None else chart.y_col)
        target_agg = new_agg or (chart.agg or "sum")
        target_time_group = None if (new_x_col and new_x_col != chart.x_col) else chart.time_group

        cols = session.dataset_meta.columns if session.dataset_meta else []
        valid, err = validation_service.validate_chart_request(
            target_x, target_y, target_type, target_agg, cols
        )
        if not valid:
            return False, err or "Invalid chart modification request."

        data_dims_changed = (
            (target_x != chart.x_col)
            or (target_y != chart.y_col)
            or (target_agg != (chart.agg or "sum"))
            or (new_top_n is not None and new_top_n != chart.top_n)
        )

        chart.chart_type = target_type
        chart.orientation = "horizontal" if target_type == "horizontal_bar" else "vertical"
        chart.x_col = target_x
        chart.y_col = target_y
        chart.agg = target_agg
        chart.time_group = target_time_group

        if new_top_n is not None:
            chart.top_n = new_top_n
        if new_sort_order is not None:
            chart.sort_order = new_sort_order
        if new_width in ("half", "full"):
            chart.width = new_width
        if new_height is not None:
            chart.height = new_height
        if new_filter_conditions is not None:
            chart.filter_conditions = new_filter_conditions
        if layout_updates:
            merged_layout = dict(chart.layout_options or {})
            merged_layout.update(layout_updates)
            chart.layout_options = merged_layout

        # Explicitly renamed charts keep their manual title across subsequent updates/filtering
        has_manual_title = bool(getattr(chart, "custom_title", False)) or (
            chart.title != prev_default_title
        )
        if new_title:
            chart.title = new_title
            chart.custom_title = True
        elif data_dims_changed and not has_manual_title:
            chart.title = cls._build_default_chart_title(
                chart.chart_type,
                chart.x_col,
                chart.y_col,
                chart.agg or "sum",
                chart.top_n,
                chart.time_group,
            )

        filtered_df = cls._get_chart_filtered_df(session, chart)
        chart.plotly_spec = visualization_service.generate_chart_spec(
            df=filtered_df,
            chart_type=chart.chart_type,
            x_col=chart.x_col,
            y_col=chart.y_col,
            color_col=chart.color_col,
            agg=chart.agg or "sum",
            top_n=chart.top_n,
            sort_order=chart.sort_order or "desc",
            time_group=chart.time_group,
            title=chart.title,
            layout_options=chart.layout_options,
        )
        session.last_modified_chart_id = chart_id
        session.selected_chart_id = chart_id
        return True, f"Updated chart '{chart.title}' ({chart.chart_type})."

    @classmethod
    def delete_chart(cls, session: SessionData, chart_id: str) -> Tuple[bool, str]:
        chart = next((c for c in session.charts if c.id == chart_id), None)
        if not chart:
            return False, f"Chart '{chart_id}' not found."
        
        session.charts = [c for c in session.charts if c.id != chart_id]
        if session.last_modified_chart_id == chart_id:
            session.last_modified_chart_id = session.charts[-1].id if session.charts else None
        if session.selected_chart_id == chart_id:
            session.selected_chart_id = None
        return True, f"Chart '{chart.title}' was deleted."

    @classmethod
    def apply_filter(cls, session: SessionData, column: str, value: Any) -> Tuple[bool, str]:
        if session.df_working is None or column not in session.df_working.columns:
            return False, f"Column '{column}' does not exist for filtering."

        if value is None or value == "" or value == [] or value == "All" or value == "all":
            if column in session.active_filters:
                del session.active_filters[column]
            for f in session.filters:
                if f.column == column:
                    f.current_value = [] if isinstance(f.current_value, list) else None
        else:
            session.active_filters[column] = value
            existing_item = next((f for f in session.filters if f.column == column), None)
            if not existing_item:
                session.filters.append(FilterItem(
                    id=f"flt_{uuid.uuid4().hex[:6]}",
                    column=column,
                    filter_type="dropdown",
                    options=[],
                    current_value=value
                ))
            else:
                existing_item.current_value = value

        cls.recompute_all(session)
        val_display = ", ".join(value) if isinstance(value, list) else str(value)
        return True, f"Applied filter on '{column}': {val_display or 'All'}."

    @classmethod
    def remove_slicer(cls, session: SessionData, column: str) -> Tuple[bool, str]:
        if column in session.active_filters:
            del session.active_filters[column]
        session.filters = [f for f in session.filters if f.column != column]
        cls.recompute_all(session)
        return True, f"Removed slicer for '{column}'."

    @classmethod
    def clear_filter(cls, session: SessionData, column: Optional[str] = None) -> Tuple[bool, str]:
        if column:
            if column in session.active_filters:
                del session.active_filters[column]
            for f in session.filters:
                if f.column == column:
                    f.current_value = [] if isinstance(f.current_value, list) else None
            msg = f"Cleared filter on '{column}'."
        else:
            session.active_filters = {}
            for f in session.filters:
                f.current_value = [] if isinstance(f.current_value, list) else None
            msg = "Cleared all dashboard filters."

        cls.recompute_all(session)
        return True, msg

    @classmethod
    def _build_tts_summary(cls, lang: str, key: str, **kw: str) -> str:
        """
        Generates concise spoken confirmation text in English, Hindi, or Marathi.
        Code-mixed dialects (Hinglish / Marathi-English) use clear English confirmations.
        """
        if lang == "Hindi":
            templates_hi = {
                "chart_created": f"आपका {kw.get('chart_type', '')} चार्ट तैयार हो गया है।",
                "chart_updated": f"चार्ट को {kw.get('chart_type', 'नए रूप')} में बदल दिया गया है।",
                "chart_deleted": "चार्ट हटा दिया गया है।",
                "kpi_created": f"{kw.get('title', 'केपीआई')} कार्ड तैयार हो गया है।",
                "slicer_added": f"{kw.get('cols', '')} फ़िल्टर जोड़ दिए गए हैं।",
                "filtered": f"डैशबोर्ड अब {kw.get('val', '')} के अनुसार फ़िल्टर किया गया है।",
                "filter_cleared": "सभी फ़िल्टर हटा दिए गए हैं।",
                "dataset_summary": f"डेटासेट में {kw.get('rows', '')} पंक्तियाँ और {kw.get('cols', '')} कॉलम हैं।",
            }
            if key in templates_hi:
                return templates_hi[key].strip()
        elif lang == "Marathi":
            templates_mr = {
                "chart_created": f"तुमचा {kw.get('chart_type', '')} चार्ट तयार झाला आहे.",
                "chart_updated": f"चार्ट {kw.get('chart_type', 'नवीन प्रकारात')} बदलला आहे.",
                "chart_deleted": "चार्ट काढून टाकला आहे.",
                "kpi_created": f"{kw.get('title', 'KPI')} कार्ड तयार झाले आहे.",
                "slicer_added": f"{kw.get('cols', '')} फिल्टर्स जोडले आहेत.",
                "filtered": f"डॅशबोर्ड आता {kw.get('val', '')} साठी फिल्टर केला आहे.",
                "filter_cleared": "सर्व फिल्टर्स काढले आहेत.",
                "dataset_summary": f"डेटासेटमध्ये {kw.get('rows', '')} ओळी आणि {kw.get('cols', '')} कॉलम आहेत.",
            }
            if key in templates_mr:
                return templates_mr[key].strip()

        templates_en = {
            "chart_created": f"Your {kw.get('chart_type', 'new')} chart has been created.",
            "chart_updated": f"Chart updated to {kw.get('chart_type', 'the new view')}.",
            "chart_deleted": "The chart has been removed.",
            "kpi_created": f"KPI card for {kw.get('title', 'metric')} has been created.",
            "slicer_added": f"{kw.get('cols', 'Filter')} {kw.get('verb', 'has')} been added.",
            "filtered": f"The dashboard is now filtered by {kw.get('val', '')}.",
            "filter_cleared": "All dashboard filters have been cleared.",
            "dataset_summary": f"Your dataset has {kw.get('rows', '')} rows and {kw.get('cols', '')} columns.",
        }
        return templates_en.get(key, "")

    @classmethod
    def process_command(
        cls,
        session: SessionData,
        command: str,
        source: str = "text",
        context_override: Optional[Dict[str, Any]] = None,
    ) -> CommandResponse:
        """
        Main entry point for conversational commands (shared by both text and voice).
        """
        t_pipeline_start = time.perf_counter()
        if session.df_working is None and not session.excel_sheets:
            return CommandResponse(
                success=False,
                detected_language="English",
                intent="ERROR",
                source=source,
                message="Please upload a dataset before giving dashboard commands.",
                tts_summary="Please upload a dataset first.",
                error_details="No active dataset in session.",
                timings_ms={"total_pipeline_ms": round((time.perf_counter() - t_pipeline_start) * 1000, 2)},
            )

        t_ctx_start = time.perf_counter()
        if context_override and "selected_chart_id" in context_override:
            sel_id = context_override["selected_chart_id"]
            if sel_id is None or any(c.id == sel_id for c in session.charts):
                session.selected_chart_id = sel_id
        context_ms = round((time.perf_counter() - t_ctx_start) * 1000, 2)

        t_intent_start = time.perf_counter()
        parse_result = intent_service.parse_command(command, session)
        if (
            parse_result.get("is_clarification_response")
            and isinstance(parse_result.get("entities"), dict)
            and parse_result["entities"].get("replay_raw_command")
            and parse_result["entities"].get("raw_command")
            and parse_result["entities"].get("target_chart_id")
        ):
            chosen_id = parse_result["entities"]["target_chart_id"]
            session.selected_chart_id = chosen_id
            parse_result = intent_service.parse_command(
                parse_result["entities"]["raw_command"],
                session,
                forced_chart_id=chosen_id,
            )
        intent = parse_result["intent"]
        lang = parse_result.get("language", "English")
        normalized_cmd = parse_result.get("normalized_command")
        intent_ms = round((time.perf_counter() - t_intent_start) * 1000, 2)

        # 1. Ambiguity handling
        if intent == "AMBIGUOUS":
            clarification = parse_result["clarification"]
            context_service.record_turn(
                session, command, clarification.question, intent, source=source, detected_language=lang
            )
            timings_ms = {
                "context_ms": context_ms,
                "intent_ms": intent_ms,
                "execution_ms": 0.0,
                "total_pipeline_ms": round((time.perf_counter() - t_pipeline_start) * 1000, 2),
            }
            if source == "voice":
                voice_logger.info(
                    "CMD(voice) lang=%s intent=AMBIGUOUS norm=%r clar=%s timings=%s",
                    lang,
                    normalized_cmd,
                    clarification.parameter_needed,
                    timings_ms,
                )
            return CommandResponse(
                success=True,
                detected_language=lang,
                intent=intent,
                normalized_command=normalized_cmd,
                source=source,
                message=clarification.question,
                tts_summary=clarification.question,
                requires_clarification=True,
                clarification=clarification,
                updated_state=session.to_dashboard_state(),
                timings_ms=timings_ms,
            )

        entities = parse_result.get("entities", {})
        affected_id = None
        success = True
        msg = ""
        tts_summary: Optional[str] = None
        t_exec_start = time.perf_counter()

        # 2. Execute intent
        if intent in ["CREATE_CHART", "SHOW_TOP_N", "COMPARE_VALUES"]:
            chart_type = entities.get("chart_type", "horizontal_bar" if intent == "SHOW_TOP_N" else "bar")
            x_col = entities.get("x_col")
            y_col = entities.get("y_col") or entities.get("metric_col")
            agg = entities.get("agg", "sum")
            top_n = entities.get("top_n")
            sort_order = entities.get("sort_order", "desc")
            time_group = entities.get("time_group")

            # Default sensible picks if answered from clarification
            meta_cols = session.dataset_meta.columns if session.dataset_meta else []
            df_cols = list(session.df_working.columns) if session.df_working is not None else []
            if not x_col and entities.get("raw_command"):
                cat_from_raw = validation_service.find_best_matching_column(
                    entities["raw_command"], meta_cols, preferred_dtype="categorical"
                )
                if cat_from_raw:
                    x_col = cat_from_raw.name
            if not x_col and not y_col:
                cats = validation_service.get_categorical_columns(meta_cols)
                nums = validation_service.get_numeric_columns(meta_cols)
                x_col = cats[0].name if cats else (df_cols[0] if df_cols else None)
                y_col = nums[0].name if nums else None
            elif not x_col and y_col:
                if chart_type != "histogram":
                    cats = validation_service.get_categorical_columns(meta_cols)
                    x_col = cats[0].name if cats else (df_cols[0] if df_cols else None)
            elif x_col and not y_col:
                if chart_type != "histogram":
                    # Do NOT auto-inject SUM of an unrelated numeric column on categorical requests
                    agg = "count"

            success, msg, chart_obj = cls.create_chart(
                session, chart_type, x_col, y_col, agg, top_n, sort_order, time_group
            )
            if success and chart_obj:
                affected_id = chart_obj.id
                readable_type = chart_type.replace("_", " ")
                tts_summary = cls._build_tts_summary(lang, "chart_created", chart_type=readable_type)

        elif intent == "CHART_MODIFY":
            target_info = entities.get("target") or {}
            target_id = entities.get("target_chart_id") or target_info.get("chart_id")
            operation = entities.get("operation", "")
            params = entities.get("parameters") or {}

            if not target_id:
                success = False
                available_titles = ", ".join(c.title for c in session.charts)
                msg = entities.get("error_message") or (
                    f"The requested chart could not be found. Available charts: {available_titles}."
                    if available_titles
                    else "No existing chart was found to modify. Create a chart first."
                )
                tts_summary = "No matching chart was found."
            elif operation == "REMOVE_CHART":
                success, msg = cls.delete_chart(session, target_id)
                affected_id = target_id
                if success:
                    tts_summary = cls._build_tts_summary(lang, "chart_deleted")
            elif operation == "APPLY_CHART_FILTER":
                f_col = params.get("column")
                f_vals = params.get("values") or []
                target_chart_obj = next((c for c in session.charts if c.id == target_id), None)
                if not f_col or not f_vals:
                    success = False
                    msg = f"Invalid filter value: could not find a matching value in dataset for '{params.get('raw_filter_text', '').strip()}'."
                    tts_summary = "No matching filter value was found in the dataset."
                elif target_chart_obj:
                    existing_fc = [
                        dict(fc) for fc in (target_chart_obj.filter_conditions or [])
                        if fc.get("column") != f_col
                    ]
                    existing_fc.append({"column": f_col, "values": list(f_vals)})
                    success, msg = cls.update_chart(
                        session,
                        target_id,
                        new_filter_conditions=existing_fc,
                    )
                    affected_id = target_id
                    if success:
                        val_str = ", ".join(str(v) for v in f_vals)
                        msg = f"Filtered '{target_chart_obj.title}' to {f_col}: {val_str}."
                        tts_summary = cls._build_tts_summary(lang, "filtered", val=val_str)
            elif operation == "REMOVE_CHART_FILTER":
                rem_col = params.get("column")
                target_chart_obj = next((c for c in session.charts if c.id == target_id), None)
                if target_chart_obj:
                    if rem_col:
                        remaining_fc = [
                            dict(fc) for fc in (target_chart_obj.filter_conditions or [])
                            if fc.get("column") != rem_col
                        ]
                    else:
                        remaining_fc = []
                    success, msg = cls.update_chart(
                        session,
                        target_id,
                        new_filter_conditions=remaining_fc,
                    )
                    affected_id = target_id
                    if success:
                        msg = f"Removed filter from '{target_chart_obj.title}'."
                        tts_summary = "Chart filter removed."
            elif operation in ("FIX_LABEL_OVERLAP", "ADJUST_CHART_LAYOUT"):
                layout_updates: Dict[str, Any] = {}
                for k in (
                    "rotate_labels", "fix_label_overlap", "fix_title_overlap",
                    "adjust_spacing", "height", "show_legend", "legend_position",
                    "show_data_labels", "show_axis_labels", "title_align", "color",
                ):
                    if k in params and params[k] is not None:
                        layout_updates[k] = params[k]
                if params.get("rotate_labels") or params.get("fix_label_overlap"):
                    layout_updates["rotate_labels"] = True
                    layout_updates["fix_label_overlap"] = True
                    layout_updates.setdefault("adjust_spacing", True)
                if operation == "FIX_LABEL_OVERLAP":
                    layout_updates.setdefault("adjust_spacing", True)

                success, msg = cls.update_chart(
                    session,
                    target_id,
                    new_width=params.get("width"),
                    new_height=params.get("height"),
                    layout_updates=layout_updates or {"adjust_spacing": True},
                )
                affected_id = target_id
                if success:
                    msg = f"Adjusted layout and appearance on '{next(c.title for c in session.charts if c.id == target_id)}'."
                    tts_summary = "Chart appearance updated."
            elif params.get("invalid_column"):
                bad_col = params["invalid_column"]
                available_names = ", ".join(c.name for c in (session.dataset_meta.columns if session.dataset_meta else []))
                success = False
                msg = f"The column '{bad_col}' does not exist in this dataset. Available columns: {available_names}."
                tts_summary = f"Column {bad_col} does not exist."
            elif operation == "UPDATE_CHART_TITLE":
                requested_title = (params.get("new_title") or params.get("title") or "").strip()
                target_before = next((c for c in session.charts if c.id == target_id), None)
                if not requested_title or not target_before:
                    success = False
                    msg = "Could not extract the new chart title or resolve the target chart."
                    tts_summary = "Could not update the chart title."
                else:
                    before_count = len(session.charts)
                    before_ids = [c.id for c in session.charts]
                    snap_self = (
                        target_before.id,
                        target_before.chart_type,
                        target_before.x_col,
                        target_before.y_col,
                        target_before.agg,
                        list((target_before.plotly_spec or {}).get("data") or []),
                    )
                    snap_others = [
                        (c.id, c.title, c.chart_type, c.x_col, c.y_col, c.agg)
                        for c in session.charts
                        if c.id != target_id
                    ]
                    success, msg = cls.rename_chart(session, target_id, requested_title)
                    updated_chart = next((c for c in session.charts if c.id == target_id), None)
                    after_others = [
                        (c.id, c.title, c.chart_type, c.x_col, c.y_col, c.agg)
                        for c in session.charts
                        if c.id != target_id
                    ]
                    verified = bool(
                        success
                        and len(session.charts) == before_count
                        and [c.id for c in session.charts] == before_ids
                        and updated_chart is not None
                        and (
                            updated_chart.id,
                            updated_chart.chart_type,
                            updated_chart.x_col,
                            updated_chart.y_col,
                            updated_chart.agg,
                            list((updated_chart.plotly_spec or {}).get("data") or []),
                        )
                        == snap_self
                        and updated_chart.title == requested_title
                        and updated_chart.custom_title is True
                        and after_others == snap_others
                    )
                    if verified:
                        affected_id = target_id
                        msg = f"Updated chart title to '{updated_chart.title}'."
                        tts_summary = "Chart title updated."
                    else:
                        success = False
                        msg = "Chart title validation failed; the dashboard state was not confirmed."
                        tts_summary = "Could not update the chart title."
            else:
                success, msg = cls.update_chart(
                    session,
                    target_id,
                    new_type=params.get("chart_type"),
                    new_title=params.get("title"),
                    new_agg=params.get("aggregation"),
                    new_top_n=params.get("top_n"),
                    new_x_col=params.get("group_by") or params.get("x_col"),
                    new_y_col=params.get("metric") or params.get("y_col"),
                    new_sort_order=params.get("sort_order"),
                    new_width=params.get("width"),
                    new_height=params.get("height"),
                    clear_y_col=bool(params.get("clear_y_col")),
                )
                affected_id = target_id
                if success:
                    updated_chart = next((c for c in session.charts if c.id == target_id), None)
                    if operation == "CHANGE_SORTING" and updated_chart:
                        order_lbl = "ascending" if updated_chart.sort_order == "asc" else "descending"
                        msg = f"Sorted '{updated_chart.title}' in {order_lbl} order."
                        tts_summary = f"Chart sorted in {order_lbl} order."
                    elif operation == "LIMIT_CATEGORIES" and updated_chart:
                        msg = f"Limited '{updated_chart.title}' to top {updated_chart.top_n} categories."
                        tts_summary = f"Showing top {updated_chart.top_n} categories."
                    elif operation in ("CHANGE_GROUPING", "CHANGE_X_AXIS", "CHANGE_Y_AXIS", "CHANGE_METRIC", "CHANGE_AGGREGATION") and updated_chart:
                        msg = f"Updated chart in place to '{updated_chart.title}'."
                        tts_summary = cls._build_tts_summary(lang, "chart_updated", chart_type=updated_chart.chart_type.replace("_", " "))
                    else:
                        tts_summary = cls._build_tts_summary(
                            lang,
                            "chart_updated",
                            chart_type=params.get("chart_type", "").replace("_", " ") or "the new view",
                        )

        elif intent in ["CHANGE_CHART_TYPE", "MODIFY_CHART"]:
            target_id = entities.get("target_chart_id")
            new_type = entities.get("chart_type")
            if not new_type and entities.get("raw_command"):
                extracted_t, token = language_service.extract_chart_type(entities["raw_command"])
                new_type = extracted_t if token else None
            if not target_id:
                success = False
                available_titles = ", ".join(c.title for c in session.charts)
                msg = entities.get("error_message") or (
                    f"The requested chart could not be found. Available charts: {available_titles}."
                    if available_titles
                    else "No existing chart was found to modify. Create a chart first."
                )
                tts_summary = "No matching chart was found."
            else:
                success, msg = cls.update_chart(session, target_id, new_type=new_type)
                affected_id = target_id
                if success:
                    tts_summary = cls._build_tts_summary(
                        lang,
                        "chart_updated",
                        chart_type=new_type.replace("_", " ") if new_type else "the new view",
                    )

        elif intent == "DELETE_CHART":
            target_id = entities.get("target_chart_id")
            if not target_id:
                success = False
                available_titles = ", ".join(c.title for c in session.charts)
                msg = entities.get("error_message") or (
                    f"Could not find the requested chart to delete. Available charts: {available_titles}."
                    if available_titles
                    else "Could not identify which chart to delete. Please select or specify the chart."
                )
                tts_summary = "Could not find the requested chart."
            else:
                success, msg = cls.delete_chart(session, target_id)
                affected_id = target_id
                if success:
                    tts_summary = cls._build_tts_summary(lang, "chart_deleted")

        elif intent == "SELECT_CHART":
            target_id = entities.get("target_chart_id")
            chart_obj = next((c for c in session.charts if c.id == target_id), None) if target_id else None
            if not chart_obj:
                success = False
                available_titles = ", ".join(c.title for c in session.charts)
                msg = (
                    f"Could not find that chart to select. Available charts: {available_titles}."
                    if available_titles
                    else "No charts exist on the dashboard yet."
                )
            else:
                session.selected_chart_id = chart_obj.id
                session.last_modified_chart_id = chart_obj.id
                affected_id = chart_obj.id
                success = True
                msg = f"Selected chart '{chart_obj.title}'."
                tts_summary = f"Selected {chart_obj.title}."

        elif intent == "CREATE_KPI":
            metric_col = entities.get("metric_col")
            agg = entities.get("agg", "sum")
            success, msg, kpi_obj = cls.create_kpi(session, metric_col, agg)
            if success and kpi_obj:
                affected_id = kpi_obj.id
                tts_summary = cls._build_tts_summary(lang, "kpi_created", title=kpi_obj.title)

        elif intent in ["ADD_SLICER", "CREATE_SLICER"]:
            cols = entities.get("columns", [])
            if not cols and entities.get("column"):
                cols = [entities.get("column")]

            if not cols:
                success = False
                msg = "Please specify which column you would like to create a slicer for."
            else:
                created_names = []
                for col_name in cols:
                    if session.df_working is not None and col_name in session.df_working.columns:
                        existing = next((f for f in session.filters if f.column == col_name), None)
                        if not existing:
                            session.filters.append(FilterItem(
                                id=f"flt_{uuid.uuid4().hex[:6]}",
                                column=col_name,
                                filter_type="dropdown",
                                options=[],
                                current_value=[]
                            ))
                        created_names.append(col_name)

                if created_names:
                    cls.recompute_all(session)
                    success = True
                    cols_joined = " and ".join(created_names) if len(created_names) == 2 else ", ".join(created_names)
                    msg = f"Added interactive slicer{'s' if len(created_names) > 1 else ''} for {cols_joined}."
                    tts_summary = cls._build_tts_summary(
                        lang,
                        "slicer_added",
                        cols=f"{cols_joined} filter{'s' if len(created_names) > 1 else ''}",
                        verb="have" if len(created_names) > 1 else "has",
                    )
                else:
                    success = False
                    msg = f"Columns {', '.join(cols)} were not found in the active dataset."

        elif intent == "APPLY_FILTER":
            col = entities.get("column")
            val = entities.get("value")
            top_n = entities.get("top_n")
            target_chart_id = entities.get("target_chart_id")

            if target_chart_id and top_n:
                success, msg = cls.update_chart(session, target_chart_id, new_top_n=top_n)
                affected_id = target_chart_id
                if success:
                    tts_summary = f"Updated chart to show top {top_n}."
            elif col and val:
                success, msg = cls.apply_filter(session, col, val)
                if success:
                    val_str = ", ".join(val) if isinstance(val, list) else str(val)
                    tts_summary = cls._build_tts_summary(lang, "filtered", val=val_str)
            elif col:
                success, msg = cls.apply_filter(session, col, [])
                if success:
                    tts_summary = f"Added filter for {col}."
            else:
                success = False
                msg = "Could not identify which value or column to filter. Try saying e.g. 'Filter the dashboard to show only Maharashtra'."
                tts_summary = "Please specify a value or column to filter."

        elif intent == "REMOVE_FILTER":
            clear_col = entities.get("column")
            success, msg = cls.clear_filter(session, column=clear_col)
            if success:
                tts_summary = (
                    f"Cleared filter on {clear_col}."
                    if clear_col
                    else cls._build_tts_summary(lang, "filter_cleared")
                )

        elif intent == "CLEAR_WORKSPACE":
            session.charts = []
            session.kpis = []
            session.filters = []
            session.active_filters = {}
            session.selected_chart_id = None
            session.last_modified_chart_id = None
            success = True
            msg = "Workspace cleared. All charts, KPIs, and filters have been reset."
            tts_summary = "Workspace cleared."

        elif intent == "EXPORT_DASHBOARD":
            fmt = entities.get("format", "zip")
            success = True
            msg = f"Ready to export dashboard in {fmt.upper()} format. Please click the Export button or use the download link."
            tts_summary = f"Dashboard is ready to export as {fmt.upper()}."

        elif intent == "EXPLORE_COLUMN":
            col_name = entities.get("column")
            filtered_df = session.get_filtered_df()
            if not col_name or session.df_working is None or col_name not in filtered_df.columns:
                success = False
                msg = f"Column '{col_name}' was not found in the active dataset."
                tts_summary = "Column not found in the active dataset."
            else:
                series = filtered_df[col_name]
                col_meta = next(
                    (c for c in (session.dataset_meta.columns if session.dataset_meta else []) if c.name == col_name),
                    None,
                )
                dtype_label = col_meta.dtype if col_meta else str(series.dtype)
                non_null = int(series.notna().sum())
                null_cnt = int(series.isna().sum())
                uniq_cnt = int(series.nunique(dropna=True))

                if dtype_label == "numeric":
                    clean_num = series.dropna()
                    min_v = round(float(clean_num.min()), 2) if len(clean_num) else 0.0
                    max_v = round(float(clean_num.max()), 2) if len(clean_num) else 0.0
                    mean_v = round(float(clean_num.mean()), 2) if len(clean_num) else 0.0
                    sum_v = round(float(clean_num.sum()), 2) if len(clean_num) else 0.0
                    entities["stats"] = {
                        "dtype": dtype_label, "non_null": non_null, "null_count": null_cnt,
                        "unique_count": uniq_cnt, "min": min_v, "max": max_v, "mean": mean_v, "sum": sum_v,
                    }
                    msg = (
                        f"Column '{col_name}' ({dtype_label}): {non_null} values, {uniq_cnt} unique, "
                        f"{null_cnt} missing. Sum={sum_v:,.2f}, Avg={mean_v:,.2f}, Min={min_v:,.2f}, Max={max_v:,.2f}."
                    )
                else:
                    top_vals = series.dropna().astype(str).value_counts().head(5)
                    top_str = ", ".join(f"{k} ({int(v)})" for k, v in top_vals.items())
                    entities["stats"] = {
                        "dtype": dtype_label, "non_null": non_null, "null_count": null_cnt,
                        "unique_count": uniq_cnt, "top_values": {str(k): int(v) for k, v in top_vals.items()},
                    }
                    msg = (
                        f"Column '{col_name}' ({dtype_label}): {non_null} values, {uniq_cnt} unique, "
                        f"{null_cnt} missing. Top values: {top_str}."
                    )
                success = True
                tts_summary = f"Column {col_name} has {uniq_cnt} unique values across {non_null} rows."

        elif intent == "ASK_QUESTION":
            if session.df_working is None:
                success = False
                msg = "No active dataset is loaded right now. Please upload a CSV or Excel file."
                tts_summary = "No active dataset is loaded."
            else:
                success = True
                total_rows = len(session.df_working)
                total_cols = len(session.df_working.columns)
                col_preview = ", ".join(str(c) for c in list(session.df_working.columns)[:6])
                msg = (
                    f"The active dataset has {total_rows} rows and {total_cols} columns: "
                    f"{col_preview}... "
                    f"You can ask me to create charts, add KPIs, apply filters, or compare metrics in English, Hindi, or Marathi."
                )
                tts_summary = f"Your dataset has {total_rows} rows and {total_cols} columns."

        elif intent == "UNCLEAR":
            success = False
            msg = "The command was empty or unclear. Please speak clearly or type an instruction like 'Create a bar chart of sales by region'."
            tts_summary = "Sorry, the command was unclear. Please try again."

        elif intent == "UNRECOGNIZED":
            success = False
            if source == "voice":
                msg = (
                    f"I heard '{command}', but I couldn't understand the dashboard action clearly. "
                    "Please repeat or edit the command in the chat box."
                )
            else:
                msg = (
                    "I couldn't match that instruction to a dashboard action. "
                    "Try commands like 'Create a bar chart of sales by region', 'Region cha pie chart banao', or 'Maharashtra cha filter lava'."
                )
            tts_summary = "Sorry, I didn't understand that command. Please repeat or edit it."

        execution_ms = round((time.perf_counter() - t_exec_start) * 1000, 2)
        if not tts_summary:
            tts_summary = msg if len(msg) <= 140 else None

        context_service.record_turn(
            session, command, msg, intent, affected_id, source=source, detected_language=lang
        )
        timings_ms = {
            "context_ms": context_ms,
            "intent_ms": intent_ms,
            "execution_ms": execution_ms,
            "total_pipeline_ms": round((time.perf_counter() - t_pipeline_start) * 1000, 2),
        }
        if source == "voice":
            voice_logger.info(
                "CMD(voice) lang=%s intent=%s ok=%s norm=%r timings=%s",
                lang,
                intent,
                success,
                normalized_cmd,
                timings_ms,
            )

        return CommandResponse(
            success=success,
            detected_language=lang,
            intent=intent,
            normalized_command=normalized_cmd,
            message=msg,
            tts_summary=tts_summary,
            source=source,
            entities=entities,
            updated_state=session.to_dashboard_state(),
            error_details=None if success else msg,
            timings_ms=timings_ms,
        )

dashboard_service = DashboardService()
