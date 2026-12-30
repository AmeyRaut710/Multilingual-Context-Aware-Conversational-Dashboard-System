import re
from typing import List, Dict, Any, Optional, Tuple
import pandas as pd
from app.models.schemas import DatasetMeta, ColumnMeta

class ValidationService:
    # Common domain synonyms for business analytics (English, Hindi, Marathi, & Devanagari transliterations)
    COLUMN_SYNONYMS = {
        "sales": ["sales", "sale", "revenue", "turnover", "विक्री", "बिक्री", "vikri", "bikri", "सेल्स", "सेल", "शेल्स", "शिल्से"],
        "revenue": ["revenue", "sales", "turnover", "विक्री", "बिक्री", "vikri", "bikri", "रेवेन्यू", "रेव्हेन्यू", "सेल्स", "शेल्स", "शिल्से"],
        "profit": ["profit", "margin", "gain", "नफा", "लाभ", "nafa", "labh", "प्रॉफिट", "प्रॉफ़िट"],
        "quantity": ["quantity", "qty", "volume", "units", "प्रमाण", "संख्या", "मात्रा", "praman", "sankhya", "क्वांटिटी", "क्वॉन्टिटी"],
        "discount": ["discount", "rebate", "offer", "सूट", "सवलत", "chhoot", "savalat", "डिस्काउंट"],
        "actual_price": ["actual price", "selling price", "net price", "ऍक्चुअल प्राईस", "अक्चुअल प्राईस", "एक्चुअल प्राइस", "अॅक्चुअल प्राइस"],
        "list_price": ["list price", "mrp", "लिस्ट प्राईस", "लिस्ट प्राइस"],
        "region": ["region", "regions", "zone", "area", "territory", "प्रदेश", "विभाग", "क्षेत्र", "pradesh", "vibhag", "रीजन", "रिजन", "प्रीजन", "पीजन"],
        "state": ["state", "states", "province", "राज्य", "rajya", "स्टेट"],
        "city": ["city", "cities", "town", "शहर", "shahar", "सिटी"],
        "category": ["category", "categories", "segment", "type", "class", "वर्ग", "प्रकार", "varga", "prakar", "कॅटेगरी", "कैटेगरी"],
        "sub_category": ["sub category", "sub categories", "subcategory", "subcategories", "sub-category", "sub-categories", "उपवर्ग", "upvarga", "सब कॅटेगरी", "सब कैटेगरी"],
        "item": ["item", "items", "आयटम", "आयटम्स", "अइटम्स", "अएटम्स", "आइटम", "आइटम्स", "वस्तू"],
        "product": ["product", "products", "product name", "उत्पादन", "प्रोडक्ट", "प्रोडक्ट्स", "प्रॉडक्ट"],
        "order_id": ["order id", "order", "orders", "order number", "ऑर्डर"],
        "date": ["date", "order date", "ship date", "time", "day", "month", "दिनांक", "तारीख", "वेळ", "dinank", "tarikh", "डेट"]
    }

    # Spoken Devanagari value aliases -> canonical Latin dataset values (checked case-insensitively)
    VALUE_ALIASES = {
        "महाराष्ट्र": "maharashtra",
        "दिल्ली": "delhi",
        "कर्नाटक": "karnataka",
        "गुजरात": "gujarat",
        "पश्चिम बंगाल": "west bengal",
        "वेस्ट बंगाल": "west bengal",
        "तमिलनाडु": "tamil nadu",
        "तामिळनाडू": "tamil nadu",
        "वेस्ट": "west",
        "पश्चिम": "west",
        "ईस्ट": "east",
        "पूर्व": "east",
        "नॉर्थ": "north",
        "उत्तर": "north",
        "साउथ": "south",
        "दक्षिण": "south",
        "सेंट्रल": "central",
        "मुंबई": "mumbai",
        "पुणे": "pune",
        "बेंगलुरु": "bengaluru",
        "इलेक्ट्रॉनिक्स": "electronics",
        "फर्निचर": "furniture",
        "फर्नीचर": "furniture",
        "टेक्नोलॉजी": "technology",
        "टेक्नॉलॉजी": "technology",
        "ऑफिस सप्लाइज": "office supplies",
    }

    # Generic English/BI instruction nouns that often appear inside compound column names
    # (e.g. "Product_Name" -> "name", "Order_Date" -> "date", "Order_ID" -> "order")
    # and must NEVER falsely trigger a column match via substring fallback alone.
    GENERIC_PART_STOPWORDS = {
        "name", "names", "title", "type", "code", "date", "time", "grade", "list", "actual", "price", "value",
    }

    @classmethod
    def find_best_matching_column(cls, text: str, available_columns: List[ColumnMeta], preferred_dtype: Optional[str] = None) -> Optional[ColumnMeta]:
        """
        Fuzzy and synonym-aware column search from natural language text.
        """
        text_lower = text.lower()
        col_names = [c.name for c in available_columns]
        
        # 1. Exact or normalized column name in text
        for col in available_columns:
            raw_col = col.name.lower().strip()
            clean_col = raw_col.replace("_", " ").strip()
            if re.search(r'\b' + re.escape(raw_col) + r'\b', text_lower) or re.search(
                r'\b' + re.escape(clean_col) + r'\b', text_lower
            ):
                if preferred_dtype is None or col.dtype == preferred_dtype:
                    return col

        # 2. Check domain synonyms (handles Devanagari matras where \b fails at end of word)
        for canonical, syn_list in cls.COLUMN_SYNONYMS.items():
            for syn in syn_list:
                syn_l = syn.lower()
                has_non_ascii = any(ord(ch) > 127 for ch in syn_l)
                matched = (
                    (syn_l in text_lower)
                    if has_non_ascii
                    else bool(re.search(r'\b' + re.escape(syn_l) + r'\b', text_lower))
                )
                if matched:
                    # Find a column in available_columns whose normalized name matches this canonical concept
                    # (token-boundary check prevents "sale" from falsely matching "Salesperson" or "Sales Grade")
                    for col in available_columns:
                        c_clean = re.sub(r"[_\-%]+", " ", col.name.lower()).strip()
                        canon_clean = canonical.replace("_", " ").strip()
                        c_words = set(c_clean.split())
                        if (
                            canon_clean == c_clean
                            or re.search(r'\b' + re.escape(canon_clean) + r'\b', c_clean)
                            or any(s.lower() == c_clean or (len(s) > 3 and s.lower() in c_words) for s in syn_list if s.isascii())
                        ):
                            if preferred_dtype is None or col.dtype == preferred_dtype:
                                return col

        # 3. Word-boundary part match (ignores generic instruction words like "name", "title", "type")
        for col in available_columns:
            clean_col = col.name.lower().replace("_", " ")
            parts = clean_col.split()
            for part in parts:
                if (
                    len(part) >= 4
                    and part not in cls.GENERIC_PART_STOPWORDS
                    and re.search(r"\b" + re.escape(part) + r"\b", text_lower)
                ):
                    if preferred_dtype is None or col.dtype == preferred_dtype:
                        return col

        return None

    @classmethod
    def find_all_matching_columns(cls, text: str, available_columns: List[ColumnMeta], preferred_dtype: Optional[str] = None) -> List[ColumnMeta]:
        """
        Extracts all columns mentioned in the text (exact, normalized, or domain synonyms).
        Preserves order of appearance in the text.
        """
        text_lower = text.lower()
        seen = set()
        matches_with_pos = []

        # 1. Exact or clean column names
        for col in available_columns:
            clean_col = col.name.lower().replace("_", " ").strip()
            pattern = r'\b' + re.escape(clean_col) + r'\b'
            m = re.search(pattern, text_lower)
            if m:
                if preferred_dtype is None or col.dtype == preferred_dtype:
                    matches_with_pos.append((m.start(), col))
                    seen.add(col.name)

        # 2. Domain Synonyms
        for canonical, syn_list in cls.COLUMN_SYNONYMS.items():
            for syn in syn_list:
                syn_l = syn.lower()
                has_non_ascii = any(ord(ch) > 127 for ch in syn_l)
                if has_non_ascii:
                    idx_pos = text_lower.find(syn_l)
                    m = re.search(re.escape(syn_l), text_lower) if idx_pos >= 0 else None
                else:
                    m = re.search(r'\b' + re.escape(syn_l) + r'\b', text_lower)
                if m:
                    for col in available_columns:
                        if col.name in seen:
                            continue
                        c_clean = re.sub(r"[_\-%]+", " ", col.name.lower()).strip()
                        canon_clean = canonical.replace("_", " ").strip()
                        c_words = set(c_clean.split())
                        if (
                            canon_clean == c_clean
                            or re.search(r'\b' + re.escape(canon_clean) + r'\b', c_clean)
                            or any(s.lower() == c_clean or (len(s) > 3 and s.lower() in c_words) for s in syn_list if s.isascii())
                        ):
                            if preferred_dtype is None or col.dtype == preferred_dtype:
                                matches_with_pos.append((m.start(), col))
                                seen.add(col.name)
                                break

        matches_with_pos.sort(key=lambda x: x[0])
        return [col for _, col in matches_with_pos]

    REQUESTED_METRIC_CONCEPTS: List[Tuple[str, List[str]]] = [
        ("Sales", ["sales", "sale", "revenue", "turnover", "विक्री", "बिक्री", "vikri", "bikri", "सेल्स", "सेल", "शेल्स", "शिल्से"]),
        ("Profit", ["profit", "margin", "नफा", "लाभ", "nafa", "labh", "प्रॉफिट", "प्रॉफ़िट"]),
        ("Quantity", ["quantity", "qty", "units", "प्रमाण", "संख्या", "मात्रा", "क्वांटिटी", "क्वॉन्टिटी"]),
        ("Discount", ["discount", "डिस्काउंट", "सवलत", "सूट"]),
        ("Actual Price", ["actual price", "ऍक्चुअल प्राईस", "अक्चुअल प्राईस", "एक्चुअल प्राइस"]),
        ("List Price", ["list price", "लिस्ट प्राईस", "लिस्ट प्राइस"]),
    ]

    @classmethod
    def resolve_columns_from_command(
        cls, text: str, available_columns: List[ColumnMeta]
    ) -> Dict[str, Any]:
        """
        Dedicated schema-grounded column resolution:
        1. Extracts exact/synonym matches for X/grouping and Y/numeric metric separately.
        2. Detects requested metric concepts (e.g. 'Sales') that do NOT exist as numeric columns
           in the active schema (without silently substituting Actual Price or Salesperson).
        3. Detects comparison intent ('vs', 'versus', 'comparing', 'and', 'ani', 'aur', 'अनी', 'आणि', 'और').
        """
        text_lower = text.lower()
        all_matched = cls.find_all_matching_columns(text, available_columns)
        resolved_y = cls.find_best_matching_column(text, available_columns, preferred_dtype="numeric")
        resolved_x = cls.find_best_matching_column(text, available_columns, preferred_dtype="categorical")

        # Also check datetime columns if no categorical matched
        if resolved_x is None:
            for col in all_matched:
                if col.dtype == "datetime":
                    resolved_x = col
                    break

        # Remove explicit Salesperson / Sales Grade false positives when detecting missing "Sales" metric
        scrubbed_for_metric = text_lower
        for col in available_columns:
            cl = col.name.lower()
            if cl in scrubbed_for_metric and col.dtype != "numeric":
                # Keep "Item" etc., scrub compound words like "salesperson" / "sales grade"
                if any(tok in cl for tok in ["sales", "price", "discount"]):
                    scrubbed_for_metric = re.sub(r'\b' + re.escape(cl) + r'\b', " ", scrubbed_for_metric)

        missing_metrics: List[str] = []
        numeric_cols = [c for c in available_columns if c.dtype == "numeric"]
        for metric_label, cues in cls.REQUESTED_METRIC_CONCEPTS:
            mentioned = any(
                (cue in scrubbed_for_metric)
                if any(ord(ch) > 127 for ch in cue)
                else bool(re.search(r'\b' + re.escape(cue) + r'\b', scrubbed_for_metric))
                for cue in cues
            )
            if not mentioned:
                continue
            # Check if ANY numeric column genuinely satisfies this metric concept
            ml_words = set(metric_label.lower().split())
            satisfied = any(
                ml_words.issubset(set(re.sub(r"[_\-%]+", " ", nc.name.lower()).split()))
                or any(
                    syn in re.sub(r"[_\-%]+", " ", nc.name.lower()).split()
                    for syn in cues
                    if syn.isascii() and len(syn) > 3
                )
                for nc in numeric_cols
            )
            if not satisfied and metric_label not in missing_metrics:
                missing_metrics.append(metric_label)

        comparison_requested = any(
            (cw in text_lower)
            if any(ord(ch) > 127 for ch in cw)
            else bool(re.search(r'\b' + re.escape(cw) + r'\b', text_lower))
            for cw in ["versus", "vs", "comparing", "compare", "against", "ani", "aani", "aur", "अनी", "आणि", "और", "विरुद्ध"]
        ) or (bool(resolved_x) and (bool(resolved_y) or bool(missing_metrics)) and bool(re.search(r'\b(?:and|with|by)\b', text_lower)))

        return {
            "resolved_x": resolved_x,
            "resolved_y": resolved_y,
            "resolved_all": all_matched,
            "missing_metrics": missing_metrics,
            "comparison_requested": comparison_requested,
        }

    @classmethod
    def find_filter_column_and_value(
        cls,
        text: str,
        df: Optional[pd.DataFrame],
        preferred_col: Optional[str] = None,
    ) -> Tuple[Optional[str], List[str]]:
        """
        Searches categorical/text columns in df for distinct values mentioned in natural language.
        Enables value-driven filtering such as "Filter the dashboard to show only Maharashtra".
        """
        if df is None or df.empty:
            return preferred_col, []

        text_lower = text.lower()
        searchable_text = text_lower
        for dev_term, latin_val in cls.VALUE_ALIASES.items():
            if dev_term in searchable_text:
                searchable_text = f"{searchable_text} {latin_val}"
        candidate_cols: List[str] = []
        if preferred_col and preferred_col in df.columns:
            candidate_cols.append(preferred_col)
        else:
            for col in df.columns:
                if df[col].dtype == object or str(df[col].dtype) in ["category", "string", "bool"]:
                    if df[col].nunique(dropna=True) <= 200:
                        candidate_cols.append(str(col))

        # Collect (col_name, value_str, match_pos) sorted by value length desc so longer exact values win
        value_candidates: List[Tuple[str, str]] = []
        for col in candidate_cols:
            vals = df[col].dropna().unique()
            for v in vals:
                v_str = str(v).strip()
                if len(v_str) >= 2 and v_str.lower() not in {"all", "sum", "avg", "top", "bar", "pie", "line"}:
                    value_candidates.append((col, v_str))

        value_candidates.sort(key=lambda item: len(item[1]), reverse=True)

        matched_by_col: Dict[str, List[str]] = {}
        matched_spans: List[Tuple[int, int]] = []

        for col, v_str in value_candidates:
            v_lower = v_str.lower()
            m = re.search(r'(?<!\w)' + re.escape(v_lower) + r'(?!\w)', searchable_text)
            if m:
                span = (m.start(), m.end())
                # Avoid matching shorter substrings inside an already matched longer value
                if any(s <= span[0] and span[1] <= e for s, e in matched_spans):
                    continue
                matched_spans.append(span)
                matched_by_col.setdefault(col, [])
                if v_str not in matched_by_col[col]:
                    matched_by_col[col].append(v_str)

        if not matched_by_col:
            return preferred_col, []

        # Pick the column with the most matched values (or preferred_col if tied)
        best_col = preferred_col if (preferred_col in matched_by_col) else max(
            matched_by_col.keys(), key=lambda c: len(matched_by_col[c])
        )
        return best_col, matched_by_col[best_col]

    @classmethod
    def get_date_column(cls, available_columns: List[ColumnMeta]) -> Optional[ColumnMeta]:
        """Find the primary datetime column in the dataset."""
        date_cols = [c for c in available_columns if c.dtype == "datetime"]
        if date_cols:
            return date_cols[0]
        # Check by name if dtype wasn't strictly parsed
        for c in available_columns:
            c_lower = c.name.lower()
            if any(term in c_lower for term in ["date", "time", "year", "month", "day"]):
                return c
        return None

    @classmethod
    def get_numeric_columns(cls, available_columns: List[ColumnMeta]) -> List[ColumnMeta]:
        return [c for c in available_columns if c.dtype == "numeric"]

    @classmethod
    def is_identifier_column(cls, col: ColumnMeta) -> bool:
        """Detects ID-like or overly high-cardinality columns unsuitable for default bar/pie grouping."""
        name_l = col.name.lower().replace(" ", "_")
        if name_l == "id" or name_l.endswith("_id") or name_l.startswith("id_"):
            return True
        if col.dtype == "categorical" and col.unique_count > 40:
            return True
        return False

    @classmethod
    def get_categorical_columns(cls, available_columns: List[ColumnMeta]) -> List[ColumnMeta]:
        cats = [
            c for c in available_columns
            if c.dtype in ["categorical", "boolean"] or (c.unique_count <= 50 and c.dtype != "datetime")
        ]
        # Rank meaningful low/medium-cardinality dimensions ahead of ID/high-cardinality columns
        def sort_key(c: ColumnMeta):
            is_id = 1 if cls.is_identifier_column(c) else 0
            ideal = 0 if (2 <= c.unique_count <= 20) else (1 if c.unique_count <= 40 else 2)
            return (is_id, ideal, c.unique_count)
        return sorted(cats, key=sort_key)

    @classmethod
    def get_meaningful_categorical_columns(
        cls,
        available_columns: List[ColumnMeta],
        exclude_col: Optional[str] = None,
    ) -> List[ColumnMeta]:
        """Returns readable categorical columns suitable for chart grouping suggestions."""
        ordered = cls.get_categorical_columns(available_columns)
        return [
            c for c in ordered
            if c.name != exclude_col and not cls.is_identifier_column(c) and 2 <= c.unique_count <= 30
        ]

    @classmethod
    def validate_chart_request(cls, 
                               x_col: Optional[str], 
                               y_col: Optional[str], 
                               chart_type: str, 
                               agg: str, 
                               available_columns: List[ColumnMeta]) -> Tuple[bool, Optional[str]]:
        """
        Analytically validate the requested visualization against dataset schema.
        """
        col_dict = {c.name: c for c in available_columns}

        # Validate x_col
        if x_col and x_col not in col_dict:
            return False, f"The column '{x_col}' does not exist in this dataset. Available columns are: {', '.join(col_dict.keys())}"

        # Validate y_col
        if y_col and y_col not in col_dict:
            return False, f"The column '{y_col}' does not exist in this dataset. Available columns are: {', '.join(col_dict.keys())}"

        # Check aggregation validity on numeric
        if y_col and col_dict[y_col].dtype != "numeric" and agg in ["sum", "avg", "median"]:
            return False, f"Cannot calculate '{agg}' on '{y_col}' because it is not a numeric column ({col_dict[y_col].dtype}). You can use 'count' instead."

        # Check chart specific requirements
        if chart_type in ["line", "area"] and x_col:
            x_meta = col_dict[x_col]
            # Line charts are best for date/time or ordered numeric
            if x_meta.dtype not in ["datetime", "numeric"] and x_meta.unique_count > 100:
                return False, f"Column '{x_col}' has too many distinct unordered values ({x_meta.unique_count}) for a {chart_type} chart."

        if chart_type in ["pie", "donut"] and x_col:
            x_meta = col_dict[x_col]
            if x_meta.dtype != "datetime" and x_meta.unique_count > 30:
                return False, f"Column '{x_col}' has {x_meta.unique_count} distinct categories. A pie or donut chart is unreadable with more than 20 categories. Consider using a bar chart or filtering for the top 5."

        return True, None

    @classmethod
    def validate_kpi_request(cls, metric_col: str, agg: str, available_columns: List[ColumnMeta]) -> Tuple[bool, Optional[str]]:
        col_dict = {c.name: c for c in available_columns}
        if metric_col not in col_dict:
            return False, f"Metric column '{metric_col}' was not found in the dataset. Available numeric metrics are: {', '.join([c.name for c in available_columns if c.dtype == 'numeric'])}"

        col_meta = col_dict[metric_col]
        if agg in ["sum", "avg", "min", "max"] and col_meta.dtype != "numeric":
            return False, f"Cannot calculate {agg.upper()} on '{metric_col}' because it contains non-numeric data ({col_meta.dtype}). Use 'count' or 'distinct_count' instead."

        return True, None

validation_service = ValidationService()

