import re
from difflib import SequenceMatcher
from typing import Dict, Any, List, Optional, Tuple
from app.models.schemas import ColumnMeta


class NormalizationService:
    """
    Context-aware multilingual command normalization layer.
    Sits between ASR/text input and intent classification to repair common
    English/Hindi/Marathi/code-mixed transcription errors using controlled
    dashboard vocabulary and the active dataset schema.
    """

    # Controlled multi-word phrase normalizations (ordered longest-first)
    PHRASE_MAP: List[Tuple[str, str]] = [
        # ASR garbles of "ek pie chart" / "ek bar chart"
        (r"\bagent\s+se\s+(?=pie|pi\b|piecha|picha|bar|line|chart)", "ek "),
        (r"\bek\s+se\s+(?=pie|pi\b|piecha|picha|bar|line|chart)", "ek "),
        (r"\bsome\s+of\s+(?=sales|profit|revenue|quantity|discount|actual|list|order)", "sum of "),
        (r"\bpart\s+chart\b", "bar chart"),
        (r"\bpie\s*cha\b", "pie chart"),
        (r"\bpi\s+cha\b", "pie chart"),
        (r"\bpicha\b", "pie chart"),
        (r"\bpai\s*chart\b", "pie chart"),
        (r"\bpay\s*chart\b", "pie chart"),
        (r"\bbar\s*cha\b", "bar chart"),
        (r"\bbarcha\b", "bar chart"),
        (r"\bline\s*cha\b", "line chart"),
        (r"\blinecha\b", "line chart"),
        (r"\bkeep\s+i\b", "kpi"),
        (r"\bk\s+p\s+i\b", "kpi"),
        # English/Marathi ASR phonetic slips around graph/display/compare/want
        (r"दिस्पले\s*करनार|दिस्पलेगरनार|डिस्प्ले\s*करणार|दिस्पले|डिस्प्ले", "display"),
        (r"ग्रिट्चा|ग्रिट|ग्राफ|ग्रेफ", "graph"),
        (r"\bgrid\b", "graph"),
        (r"कंपरेद|कंपेअर|कम्पेअर", "compare"),
        (r"मलाई\s+(?=बार|पाई|पाय|लाईन|लाइन|चार्ट|bar|pie|line|chart)|(?:मला|मुला)\s+एक\s+(?=बार|पाई|पाय|लाईन|लाइन|चार्ट|bar|pie|line|chart)", "mala ek "),
        (r"मला|मुला", "mala"),
        (r"पाहिजे|पायजे|वाईजे", "pahije"),
        (r"अनी|आणि", "and"),
        (r"और", "and"),
        # Devanagari chart & KPI equivalents (including common Marathi-English ASR forms like पाय चाट / बाई चाट / केपीआय)
        (r"(?:पाई|पाय|बाई|भाई)\s*(?:चार्ट|चाट)", "pie chart"),
        (r"वृत्तालेख", "pie chart"),
        (r"बार\s*(?:चार्ट|चाट)", "bar chart"),
        (r"स्तंभ\s*आलेख", "bar chart"),
        (r"(?:लाइन|लाईन)\s*(?:चार्ट|चाट)", "line chart"),
        (r"रेखा\s*चार्ट|रेषा\s*आलेख", "line chart"),
        (r"डोनट\s*(?:चार्ट|चाट)", "donut chart"),
        (r"हिस्टोग्राम", "histogram"),
        (r"के\.?\s*पी\.?\s*(?:आई|आय)|केपीआई|केपीआय|कपीआय", "kpi"),
        # Marathi phonetic ASR garbles for English BI openers / columns
        (r"मेक्र\s+(?=पाय|पाई|pie|बार|bar|लाइन|लाईन|line|चार्ट|चाट|chart)", "make "),
        (r"प्रीजन|पीजन", "region"),
        # Devanagari BI column & analytics terms (preserves raw_text separately for debugging)
        (r"रीजन|रिजन", "region"),
        (r"स्टेट", "state"),
        (r"अएटम्स|अइटम्स|आयटम्स|आइटम्स|आयटम|आइटम", "item"),
        (r"ऍक्चुअल\s*प्राईस|अक्चुअल\s*प्राईस|एक्चुअल\s*प्राइस|अॅक्चुअल\s*प्राइस", "actual price"),
        (r"लिस्ट\s*प्राईस|लिस्ट\s*प्राइस", "list price"),
        (r"शेल्स|शिल्से|सेल्स|सेल", "sales"),
        (r"प्रॉफिट|प्रॉफ़िट", "profit"),
        (r"कॅटेगरी|कैटेगरी", "category"),
        (r"डॅशबोर्ड|डैशबोर्ड", "dashboard"),
        (r"काउंट", "count"),
        (r"एव्हरेज|अव्हरेज", "average"),
        (r"मिडियन|मीडियन|मध्यक", "median"),
        (r"डेटा\s*लेबल्स|डेटा\s*लेबल", "data labels"),
        (r"लेजेंड|लीजेंड", "legend"),
        (r"मोठा|बडा", "enlarge"),
        (r"छोटा", "shrink"),
        (r"सॉर्ट", "sort"),
        (r"असेंडिंग", "ascending"),
        (r"डिसेंडिंग", "descending"),
        # Devanagari verbs / particles -> normalized alongside original context
        (r"तयार\s+करा", "tayar kara"),
        (r"मध्ये\s+बदला|मध्ये\s+बदल", "madhe badal"),
        (r"में\s+बदलो|में\s+बदल", "mein badlo"),
        (r"बदला|बदलो", "badlo"),
        (r"चे\s+नाव|चं\s+नाव|च\s+नाव|चा\s+नाव", "che naav"),
        (r"का\s+नाम", "ka naam"),
        (r"चें(?:ज|च|ग)\s*कर(?:ून|ो)?", "change kar"),
        (r"ठेवा|ठेव", "theva"),
        (r"रखो", "rakho"),
        (r"सोबत", "sobat"),
        (r"दाखवा", "dakhva"),
        (r"दिखाओ", "dikhao"),
        (r"बनाओ", "banao"),
        (r"बनवा", "banva"),
        (r"बनुम|बनवून|बनव|बनु|बनू", "banav"),
        (r"नुसार|नूसार", "nusar"),
        (r"आता", "ata"),
        (r"(?:^|(?<=\s))(?:चा|ची|चे)(?=\s|$)", "cha"),
        (r"(?:^|(?<=\s))ला(?=\s|$)", "la"),
        (r"\bbanav\b", "banav"),
        # Roman Hindi / Marathi verb variants
        (r"\btayyar\s+kara?\b", "tayar kara"),
        (r"\btaiyar\s+kara?\b", "tayar kara"),
        (r"\btayar\s+kar\b", "tayar kara"),
        (r"\bdakhav\b", "dakhva"),
        (r"\bdakhwa\b", "dakhva"),
        (r"\bdakva\b", "dakhva"),
        (r"\bdikhaoo\b", "dikhao"),
        # Marathi / Hindi filter apply cues
        (r"(?:फिल्टर|फ़िल्टर)\s*(?:लावा|लाव)", "filter lav"),
        (r"(?:फ़िल्टर|फिल्टर)\s*लगाओ", "filter lagao"),
        (r"फिल्टर|फ़िल्टर", "filter"),
        (r"\blaava\b|\blaawa\b", "lava"),
        (r"\blaav\b", "lav"),
        (r"\blagaao\b", "lagao"),
        # Grouping connectors
        (r"\bke\s+hisaab\s+se\b|\bke\s+hisab\s+se\b|\bke\s+hisaab\b|\bke\s+hisab\b", "ke according"),
        (r"के\s+हिसाब\s+से|के\s+अनुसार", "ke according"),
        (r"\bnoosar\b|\bnusaar\b|\bnoosaar\b", "nusar"),
    ]

    # Context-guarded verb/term fixes (only applied when dashboard/chart words exist)
    CONTEXT_VERB_MAP: List[Tuple[str, str]] = [
        (r"\bbano\b", "banao"),
        (r"\bbanaoo\b", "banao"),
        (r"\bbanau\b", "banao"),
        (r"\bbana\s+do\b", "banao"),
        (r"\bchata\b", "chart"),
        (r"\bchaart\b", "chart"),
        (r"\bchrt\b", "chart"),
        (r"चार्ट|चाट", "chart"),
        (r"\bसम\b", "sum"),
        (r"(?<=\s)कर$", "kar"),
        (r"^कर(?=\s)", "kar"),
    ]

    # Stopwords that must NEVER be fuzzy-replaced by a dataset column name
    PROTECTED_TOKENS = {
        "the", "and", "for", "with", "from", "that", "this", "into", "only", "show",
        "make", "create", "draw", "plot", "chart", "graph", "grid", "part", "display", "displayed",
        "generate", "versus", "vs", "comparing", "compare", "pie", "bar", "line", "dashboard",
        "donut", "area", "box", "scatter", "histogram", "heatmap", "horizontal",
        "kpi", "slicer", "slicers", "filter", "filters", "total", "average", "avg",
        "count", "sum", "min", "max", "top", "bottom", "sort", "title", "change",
        "modify", "replace", "delete", "remove", "clear", "reset", "export",
        "banao", "banav", "banva", "dikhao", "dakhva", "dakhav", "tayar", "kara", "karo", "kar", "badlo",
        "badla", "badal", "lagao", "lava", "lav", "hatao", "kadha", "ek", "eka", "cha", "chi",
        "che", "la", "ka", "ki", "ke", "ko", "mein", "madhe", "ata", "nusar", "according",
        "naav", "nav", "naam", "name", "theva", "thev", "rakho", "rakh", "sobt", "sobat", "ch", "select",
        "madhye", "madhe", "madhun", "chya", "aivaji", "chyavaji", "jagah", "badle", "ghe", "ghya",
        "motha", "chota", "bada", "enlarge", "shrink", "bigger", "smaller", "resize", "horizontal",
        "vertical", "legend", "labels", "label", "rotate", "center", "align", "color", "colour",
        "median", "fakt", "sirf", "bottom", "lowest",
        "hisaab", "hisab", "wise", "by", "of", "in", "to", "a", "an", "it", "is",
        "mala", "pahije", "jo", "ani", "aur",
        "not", "good", "looking", "can", "you", "please", "monthly", "yearly",
        "daily", "quarterly", "sales", "profit", "revenue", "region", "state",
        "category", "product", "products", "item", "items", "quantity", "discount", "order",
        "first", "second", "third", "last", "five", "ten", "all", "one", "two", "so", "one",
    }

    @staticmethod
    def _consonant_skeleton(word: str) -> str:
        return re.sub(r"[aeiouy_\s]", "", word.lower())

    @classmethod
    def _has_bi_context(cls, text_lower: str) -> bool:
        cues = [
            "chart", "pie", "bar", "line", "donut", "histogram", "scatter", "kpi",
            "slicer", "filter", "banao", "banav", "banva", "dikhao", "dakhva", "dakhav", "tayar",
            "kara", "karo", "kar", "lava", "lav", "lagao", "nusar", "hisaab", "hisab", "cha", "badal", "ata",
            "कुल", "एकूण", "बिक्री", "विक्री", "क्षेत्र", "प्रदेश", "रीजन", "प्रीजन", "सेल्स", "प्रॉफिट",
            "चार्ट", "चाट", "आलेख", "फिल्टर", "बनव", "बनु", "बनवा", "दाखवा", "बदल",
        ]
        return any(c in text_lower for c in cues)

    @classmethod
    def _split_devanagari_compounds(cls, text: str) -> Tuple[str, List[str]]:
        """
        Splits common Marathi/Hindi Devanagari sandhi/vibhakti suffixes
        (e.g., 'विक्रीनुसार' -> 'विक्री nusar', 'प्रदेशानुसार' -> 'प्रदेश nusar',
        'महाराष्ट्राचा' -> 'महाराष्ट्र cha') while keeping tokens readable.
        """
        changes: List[str] = []
        updated = text

        compound_rules = [
            (r"विक्रीनुसार", "विक्री nusar"),
            (r"बिक्रीनुसार", "बिक्री nusar"),
            (r"प्रदेशानुसार", "प्रदेश nusar"),
            (r"क्षेत्रानुसार", "क्षेत्र nusar"),
            (r"विभागानुसार", "विभाग nusar"),
            (r"राज्यानुसार", "राज्य nusar"),
            (r"वर्गानुसार", "वर्ग nusar"),
            (r"रीजननुसार|रिजननुसार", "रीजन nusar"),
            (r"स्टेटनुसार", "स्टेट nusar"),
            (r"कॅटेगरीनुसार|कैटेगरीनुसार", "कॅटेगरी nusar"),
            (r"सेल्सनुसार", "सेल्स nusar"),
            (r"प्रॉफिटनुसार", "प्रॉफिट nusar"),
            (r"विक्रीचा|विक्रीची|विक्रीचे", "विक्री cha"),
            (r"बिक्रीका|बिक्रीकी", "बिक्री ka"),
            (r"सेल्सचा|सेल्सची|सेल्सचे", "सेल्स cha"),
            (r"प्रॉफिटचा|प्रॉफिटची|प्रॉफिटचे", "प्रॉफिट cha"),
            (r"रीजनचा|रीजनची|रीजनचे", "रीजन cha"),
            (r"कॅटेगरीचा|कॅटेगरीची|कॅटेगरीचे|कैटेगरीचा", "कॅटेगरी cha"),
            (r"आयटमचा|आयटमची|आयटमचे", "आयटम cha"),
            (r"चार्टला|चाटला", "चार्ट la"),
            (r"चार्टचा|चार्टची", "चार्ट cha"),
            (r"फिल्टरचा|फिल्टरला", "फिल्टर cha"),
            (r"महाराष्ट्राचा|महाराष्ट्राची|महाराष्ट्राचे", "महाराष्ट्र cha"),
        ]
        for pat, repl in compound_rules:
            if re.search(pat, updated):
                updated = re.sub(pat, repl, updated)
                changes.append(f"compound:{pat}->{repl}")

        return updated, changes

    DEVANAGARI_STOPWORDS = {
        "चा", "ची", "चे", "ला", "का", "की", "के", "को", "में", "से", "पर",
        "मला", "मुला", "मुझे", "एक", "दो", "पाहिजे", "पायजे", "बनवा", "बनव", "बनाओ",
        "दाखवा", "दिखाओ", "करा", "करो", "कर", "पाय", "पाई", "बार", "लाईन", "लाइन",
        "चार्ट", "चाट", "ग्राफ", "आणि", "अनी", "और", "नुसार", "नूसार", "ठेवा", "रखो",
        "नाव", "नाम", "होय", "नाही", "माझ्या", "तुम्ही", "या", "हा", "ही", "हे", "तो", "ती", "ते",
        "मध्ये", "मधून", "सोबत", "फक्त", "सिर्फ", "वर", "खाली", "दिस्पले", "डिस्प्ले", "करनार", "करणार",
    }

    _DEV_CONSONANTS: Dict[str, str] = {
        "क": "k", "क़": "k", "ख": "kh", "ख़": "kh", "ग": "g", "ग़": "g", "घ": "gh", "ङ": "n",
        "च": "ch", "छ": "chh", "ज": "j", "ज़": "j", "झ": "jh", "ञ": "n",
        "ट": "t", "ठ": "th", "ड": "d", "ड़": "d", "ढ": "dh", "ढ़": "dh", "ण": "n",
        "त": "t", "थ": "th", "द": "d", "ध": "dh", "न": "n",
        "प": "p", "फ": "f", "फ़": "f", "ब": "b", "भ": "bh", "म": "m",
        "य": "y", "र": "r", "ऱ": "r", "ल": "l", "ळ": "l", "व": "v",
        "श": "sh", "ष": "sh", "स": "s", "ह": "h",
    }
    _DEV_INDEP_VOWELS: Dict[str, str] = {
        "अ": "a", "आ": "a", "इ": "i", "ई": "i", "उ": "u", "ऊ": "u",
        "ऋ": "ri", "ऍ": "e", "ऎ": "e", "ए": "e", "ऐ": "e", "ऑ": "o", "ऒ": "o", "ओ": "o", "औ": "o",
    }
    _DEV_MATRAS: Dict[str, str] = {
        "ा": "a", "ि": "i", "ी": "i", "ु": "u", "ू": "u", "ृ": "r",
        "ॅ": "e", "े": "e", "ै": "e", "ॉ": "o", "ो": "o", "ौ": "o",
        "ं": "n", "ँ": "n", "ः": "h",
    }

    @classmethod
    def _devanagari_to_phonetic(cls, word: str) -> str:
        out: List[str] = []
        i = 0
        n = len(word)
        while i < n:
            ch = word[i]
            if i + 1 < n and word[i + 1] == "\u093c":  # nukta
                pair = ch + "\u093c"
                if pair in cls._DEV_CONSONANTS:
                    ch = pair
                    i += 1
            if ch in cls._DEV_CONSONANTS:
                out.append(cls._DEV_CONSONANTS[ch])
                nxt = word[i + 1] if i + 1 < n else ""
                if nxt == "\u094d":  # virama/halant
                    i += 2
                    continue
                if nxt in cls._DEV_MATRAS:
                    out.append(cls._DEV_MATRAS[nxt])
                    i += 2
                    continue
                if i + 1 < n and word[i + 1] in cls._DEV_CONSONANTS:
                    out.append("a")
            elif ch in cls._DEV_INDEP_VOWELS:
                out.append(cls._DEV_INDEP_VOWELS[ch])
            elif ch in cls._DEV_MATRAS:
                out.append(cls._DEV_MATRAS[ch])
            i += 1
        return "".join(out)

    @staticmethod
    def _phonetic_latin_key(word: str) -> str:
        w = re.sub(r"[_\-\s]+", "", word.lower())
        w = w.replace("ph", "f").replace("w", "v").replace("q", "k")
        w = re.sub(r"c(?![h])", "k", w)
        w = re.sub(r"(.)\1+", r"\1", w)
        return w

    @classmethod
    def _fuzzy_match_devanagari_columns(
        cls, text: str, available_columns: List[ColumnMeta]
    ) -> Tuple[str, List[str]]:
        """
        General Devanagari-to-Latin phonetic column recovery against the active dataset schema.
        Resolves Devanagari transliterations (e.g. 'कॅटेगरी', 'कैटिगरी', 'क्या ते की जी')
        to exact column names only when unambiguous against available_columns.
        """
        if not available_columns or not any("\u0900" <= ch <= "\u097f" for ch in text):
            return text, []

        col_lookup = [
            (cname, cls._phonetic_latin_key(cname), cls._consonant_skeleton(cls._phonetic_latin_key(cname)))
            for c in available_columns
            for cname in [c.name if hasattr(c, "name") else str(c)]
        ]
        if not col_lookup:
            return text, []

        changes: List[str] = []
        words = text.split()
        rebuilt: List[str] = []
        i = 0
        while i < len(words):
            w = words[i]
            clean_w = re.sub(r"[^\u0900-\u097f]", "", w)
            is_dev = bool(clean_w) and len(clean_w) == len(re.sub(r"[.,?!\"']", "", w))
            if not is_dev or clean_w in cls.DEVANAGARI_STOPWORDS:
                # Check multi-word Devanagari phonetic span only right before postposition ('cha'/'la'/'nusar'/...)
                rebuilt.append(w)
                i += 1
                continue

            # 1. Try single Devanagari token
            phon = cls._phonetic_latin_key(cls._devanagari_to_phonetic(clean_w))
            skel = cls._consonant_skeleton(phon)
            if len(phon) >= 3 and skel:
                scored: List[Tuple[float, str]] = []
                for col_orig, col_key, col_skel in col_lookup:
                    if not col_key or phon[0] != col_key[0]:
                        continue
                    r_full = SequenceMatcher(None, phon, col_key).ratio()
                    r_skel = SequenceMatcher(None, skel, col_skel).ratio() if col_skel else 0.0
                    comb = 0.5 * r_full + 0.5 * r_skel
                    scored.append((comb, col_orig))
                scored.sort(reverse=True)
                if scored:
                    best_score, best_col = scored[0]
                    second_score = scored[1][0] if len(scored) > 1 else 0.0
                    if best_score >= 0.76 and (len(col_lookup) == 1 or (best_score - second_score) >= 0.12):
                        punct = w[len(clean_w):] if w.startswith(clean_w) else ""
                        rebuilt.append(best_col + punct)
                        changes.append(f"dev_phonetic:{clean_w}->{best_col}({best_score:.2f})")
                        i += 1
                        continue

            # 2. Try 2-4 adjacent Devanagari tokens immediately preceding a Marathi/Hindi postposition
            matched_span = False
            for span_len in (4, 3, 2):
                if i + span_len >= len(words):
                    continue
                next_tok = words[i + span_len].lower()
                if next_tok not in ("cha", "chi", "che", "la", "ka", "ki", "ke", "ko", "nusar"):
                    continue
                span_words = words[i : i + span_len]
                if not all(re.fullmatch(r"[\u0900-\u097f]+", sw) for sw in span_words):
                    continue
                if any(sw in {"चा", "ची", "चे", "ला", "बनवा", "बनव", "बनाओ", "दाखवा", "दिखाओ", "पाय", "पाई", "बार", "चार्ट"} for sw in span_words):
                    continue
                span_phon = cls._phonetic_latin_key("".join(cls._devanagari_to_phonetic(sw) for sw in span_words))
                span_skel = cls._consonant_skeleton(span_phon)
                if len(span_phon) >= 5 and len(span_skel) >= 3:
                    scored = []
                    for col_orig, col_key, col_skel in col_lookup:
                        if not col_key or span_phon[0] != col_key[0]:
                            continue
                        r_full = SequenceMatcher(None, span_phon, col_key).ratio()
                        r_skel = SequenceMatcher(None, span_skel, col_skel).ratio() if col_skel else 0.0
                        comb = 0.35 * r_full + 0.65 * r_skel
                        if r_skel >= 0.74:
                            scored.append((comb, col_orig))
                    scored.sort(reverse=True)
                    if scored:
                        best_score, best_col = scored[0]
                        second_score = scored[1][0] if len(scored) > 1 else 0.0
                        if best_score >= 0.67 and (len(col_lookup) == 1 or (best_score - second_score) >= 0.20):
                            rebuilt.append(best_col)
                            changes.append(f"dev_span_phonetic:{' '.join(span_words)}->{best_col}({best_score:.2f})")
                            i += span_len
                            matched_span = True
                            break
            if matched_span:
                continue

            rebuilt.append(w)
            i += 1

        return " ".join(rebuilt), changes

    @classmethod
    def _fuzzy_match_columns(
        cls, text: str, available_columns: List[ColumnMeta]
    ) -> Tuple[str, List[str]]:
        """
        Context-aware phonetic correction for garbled column names
        (e.g. 'Regen' -> 'Region', 'prafet' -> 'Profit') validated against actual columns.
        """
        if not available_columns:
            return text, []

        changes: List[str] = []
        col_lookup = [
            (cname, cname.lower(), cls._consonant_skeleton(cname))
            for c in available_columns
            for cname in [c.name if hasattr(c, "name") else str(c)]
        ]
        tokens = re.findall(r"[A-Za-z0-9_]+|[^\sA-Za-z0-9_]+|\s+", text)
        rebuilt: List[str] = []

        for tok in tokens:
            if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{3,}", tok):
                rebuilt.append(tok)
                continue

            tok_l = tok.lower()
            if tok_l in cls.PROTECTED_TOKENS or any(tok_l == cname_l for _, cname_l, _ in col_lookup):
                rebuilt.append(tok)
                continue

            tok_skel = cls._consonant_skeleton(tok_l)
            best_col: Optional[str] = None
            best_score = 0.0

            for col_orig, col_l, col_skel in col_lookup:
                clean_col_l = col_l.replace("_", "")
                ratio = SequenceMatcher(None, tok_l, clean_col_l).ratio()
                skel_ratio = (
                    SequenceMatcher(None, tok_skel, col_skel).ratio()
                    if (tok_skel and col_skel)
                    else 0.0
                )
                combined = 0.6 * ratio + 0.4 * skel_ratio
                if tok_l[0] == clean_col_l[0] and combined > best_score:
                    best_score = combined
                    best_col = col_orig

            if best_col and best_score >= 0.80:
                rebuilt.append(best_col)
                changes.append(f"col_phonetic:{tok}->{best_col}({best_score:.2f})")
            else:
                rebuilt.append(tok)

        return "".join(rebuilt), changes

    @classmethod
    def normalize(
        cls,
        raw_text: str,
        available_columns: Optional[List[ColumnMeta]] = None,
        has_chart_context: bool = False,
    ) -> Dict[str, Any]:
        """
        Normalizes raw text/ASR output into canonical dashboard phrasing while
        tracking applied transformations and retaining raw_text.
        """
        text = raw_text.strip()
        if not text:
            return {
                "raw_text": raw_text,
                "normalized_text": "",
                "transformations": [],
                "has_bi_context": False,
            }

        transformations: List[str] = []
        work = text

        # 1. Split common Devanagari sandhi compounds
        work, dev_changes = cls._split_devanagari_compounds(work)
        transformations.extend(dev_changes)

        # 2. Apply controlled multilingual phrase normalizations
        work_lower = work.lower()
        for pat, repl in cls.PHRASE_MAP:
            new_work, count = re.subn(pat, repl, work_lower, flags=re.IGNORECASE)
            if count > 0:
                work_lower = new_work
                transformations.append(f"phrase:{pat}->{repl}")

        # 3. Context-guarded verb/chart repairs (only when BI context exists)
        has_context = has_chart_context or cls._has_bi_context(work_lower)
        if has_context:
            for pat, repl in cls.CONTEXT_VERB_MAP:
                new_work, count = re.subn(pat, repl, work_lower, flags=re.IGNORECASE)
                if count > 0:
                    work_lower = new_work
                    transformations.append(f"context_verb:{pat}->{repl}")

            # 4. Schema-aware phonetic column recovery (English & Devanagari -> exact dataset columns)
            if available_columns:
                work_lower, dev_col_changes = cls._fuzzy_match_devanagari_columns(work_lower, available_columns)
                transformations.extend(dev_col_changes)
                work_lower, col_changes = cls._fuzzy_match_columns(work_lower, available_columns)
                transformations.extend(col_changes)
                col_names_l = {
                    (c.name if hasattr(c, "name") else str(c)).lower()
                    for c in available_columns
                }
                if "region" in col_names_l and "reason" not in col_names_l:
                    new_w, cnt = re.subn(r"\b(by|of|vs|versus)\s+reason\b", r"\1 region", work_lower)
                    if cnt > 0:
                        work_lower = new_w
                        transformations.append("phrase:reason->region")

        # Collapse extra whitespace cleanly
        normalized = re.sub(r"\s+", " ", work_lower).strip()
        return {
            "raw_text": raw_text,
            "normalized_text": normalized,
            "transformations": transformations,
            "has_bi_context": has_context or cls._has_bi_context(normalized),
        }


normalization_service = NormalizationService()
