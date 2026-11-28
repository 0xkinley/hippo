"""Check manuscript claims against independently retrieved, project-bound evidence."""
from decimal import Decimal
from difflib import SequenceMatcher
from functools import lru_cache
import re

from .. import clinical_manuscript, lab_analysis, manuscript, manuscript_text, study_types
from . import analysis_target, interpreter, literature, runtime, validation
from .contracts import AGGREGATES, FREE_OBJECT, PMID, PUBLIC, RECEIPTS, _tool, array, choice, obj, text

NAME = "claim_checker"
HEADLINE = "Claim review of the saved manuscript"
PAGE = "inspect_manuscript_claims"
PAPER = "open_claim_paper"
ASSESS = "assess_manuscript_claims"
LABELS = ("supported", "partially_supported", "unsupported", "contradicted", "citation_mismatch")
BLOCKING = frozenset(("unsupported", "contradicted", "citation_mismatch"))
EXACT = "The statement matches the pinned source."
AUTHOR_METHOD = "Researcher-reported method in the saved Methods field"
AUTHOR_REASON = "The researcher recorded this method. The saved wording documents their report."
PRIVATE = "Check this statement locally. Its wording cannot enter the agent transcript."
LOCAL = "[Review this claim in the saved paragraph.]"
PAGE_SIZE = 12
PAGE_NUMBER = {"type":"integer", "minimum":1, "maximum":2000}
SENTENCE = re.compile(r"(?<=[.!?;])\s+|\n+")
CLAUSE = re.compile(r",?\s+(?:whereas|but|and)\s+(?=(?:the |all |our |their |it |we |they )?[^,.;]{1,48}\b(?:was|were|caused|proved|prevented|increased|decreased|demonstrated|shows?|found)\b)", re.I)
NEGATIVE = re.compile(r"\b(?:no|not|never|neither|without|failed to)\b", re.I)
CAUSAL = re.compile(r"\b(?:caus(?:e[ds]?|ing)|prevent(?:ed|s)?|cures?|eliminat(?:ed|es)|led to|proved|proves)\b", re.I)
NULL = re.compile(r"\b(?:no (?:effect|difference)|equivalen(?:t|ce)|proved ineffective)\b", re.I)
SUBGROUP = re.compile(r"\b(?:subgroup|older (?:men|women|adults)|only (?:among|in)|stronger (?:among|in))\b", re.I)
OWN_STUDY = re.compile(r"\b(?:we|our|(?:this|the present|the current|the saved) (?:analysis|study|sample|cohort|experiment))\b", re.I)
QUALIFIED = re.compile(r"[;,]|\b(?:and|or|but|whereas|although|unless|except|only|however|assuming|"
                       r"possibly|may|might|could|among|if|they|their|this|these|those)\b", re.I)
STOP = set("a an and are as at by for from in into is it of on or the this to was were with our study observed".split())
SAVED_PRIMARY = "Saved primary comparison"
PRIMARY_POINT = re.compile(
    r"(?:our (?:saved |locked |prespecified |planned )?|the (?:saved|locked) |this study's )"
    r"primary (?P<contrast>interaction|contrast|comparison)(?: (?:effect|point estimate|estimate))? "
    r"(?:was(?: estimated (?:at|as))?|is|(?:estimated|showed|yielded|reported) (?:a|an) (?:difference|effect|estimate) of) "
    rf"(?P<number>{manuscript_text.NUMBER.pattern})\s*(?P<unit>.+)", re.I)


def _parts(value):
    continuation = False
    for sentence in SENTENCE.split(value.strip()):
        if not sentence:
            continue
        clauses = CLAUSE.split(sentence)
        compound = continuation or sentence.endswith(";") or len(clauses) > 1
        continuation = sentence.endswith(";")
        for clause in clauses:
            if clause.strip():
                yield clause.strip(), tuple(manuscript_text.CITATION.findall(sentence)), compound


def _split(value):
    return ((claim,pmids) for claim,pmids,_ in _parts(value))


def entries(draft, section_id=None):
    """Stable section/paragraph coordinates, resolved to private IDs only in the local UI."""
    items = []
    for section in draft["sections"]:
        if section_id and section["id"] != section_id:
            continue
        for p, paragraph in enumerate(section["paragraphs"], 1):
            # Bibliography entries are single source records, including journal abbreviations.
            clauses = [(paragraph["text"], (), False)] if section["id"] == "references" else _parts(paragraph["text"])
            for c, (claim, pmids, compound) in enumerate(clauses, 1):
                items.append({"section_id":section["id"], "paragraph_id":paragraph["id"], "text":claim,
                              "anchor":f"{section['id']}.{p}.{c}", "compound":compound, "pmids":list(dict.fromkeys(pmids))})
    return items


def _plain(value):
    return " ".join(manuscript_text.CITATION.sub("",value).casefold().replace("−","-").split()).strip(" .,;:")


def _words(value):
    return set(re.findall(r"[a-z]+", _plain(value))) - STOP


def _signals(value):
    return set(re.findall(r"\b(?:higher|lower|increase[ds]?|decrease[ds]?|rise|fall|exposed|control|adjusted|unadjusted|"
                          r"odds ratio|risk ratio|hazard ratio|risk difference|median|mean|baseline|follow.up|"
                          r"male|female|before|after|masked|unmasked)\b", _plain(value)))


def _quantities(value):
    """Preserve quantity order, units and inequality direction in the quoted evidence."""
    value = _plain(value)
    tokens = []
    for match in manuscript_text.NUMBER.finditer(value):
        prefix = re.search(r"(?:\b(p|n)\s*)?(<=|>=|<|>|≤|≥|=)\s*$", value[:match.start()])
        qualifier = "".join(part or "" for part in prefix.groups()) if prefix else ""
        unit = re.match(r"\s*(%|mg/kg|mg/dl|mmol/l|mmhg|percentage points|days?|weeks?|years?)\b|\s*(%)", value[match.end():])
        tokens.append((manuscript_text._normal_number(match[0]),qualifier,unit[0].strip() if unit else ""))
    return tokens


def _supported_numbers(claim, quote):
    # A source with the right tokens in reversed order cannot support swapped group estimates.
    observed = iter(_quantities(quote))
    for value, qualifier, unit in _quantities(claim):
        if not any(value == v and (qualifier == q or qualifier == "" and q == "=") and unit == u for v,q,u in observed):
            return False
    spoken = iter(m.group().casefold() for m in validation._SPOKEN_NUMBER.finditer(_plain(quote)))
    if not all(any(s == m.group().casefold() for s in spoken) for m in validation._SPOKEN_NUMBER.finditer(_plain(claim))):
        return False
    return validation._numbers(manuscript_text.CITATION.sub("",claim)) <= validation._numbers(manuscript_text.CITATION.sub("",quote))


def _candidate_score(claim, quote):
    if _equivalent_method(claim,quote):
        return 2
    tokens = _words(claim)
    common = tokens & _words(quote)
    return len(common) / max(1,len(tokens)) + .15 * SequenceMatcher(None,_plain(claim),_plain(quote)).ratio() if common else 0


_REPORTER = r"study|analysis|investigators|researchers|authors"
_REPORTED = r"assessed|evaluated|measured|recorded|documented|retained|analysed|analyzed|reviewed"
def _method_statement(sentence):
    """Keep the verb, object, timing and any named actor when comparing active and passive voice."""
    s = _plain(sentence)
    if _quantities(s) or QUALIFIED.search(s) or NEGATIVE.search(s):
        return None
    active = re.fullmatch(rf"(?:the )?({_REPORTER}) ({_REPORTED}) (.+)",s)
    if active:
        actor,verb,subject = active.groups()
        return verb,subject,actor
    passive = re.fullmatch(rf"(.+?) (?:was|were) ({_REPORTED})(?: (?:by|in) (?:the )?({_REPORTER}))?",s)
    if passive:
        subject,verb,actor = passive.groups()
        return verb,subject,actor
    allocation = re.fullmatch(r"(?:group (?:assignment|allocation) (?:occurred|took place|was performed)|"
                              r"(?:the )?(participants|patients|subjects|animals|mice|volunteers) were "
                              r"(?:assigned|allocated) to groups) (before|after|during) (.+)",s)
    if allocation:
        subjects,when,event = allocation.groups()
        return "group allocation", (when,event), subjects
    # Keep both the collection and the entire eligibility group when the
    # manuscript rewrites an inclusion or exclusion in the passive voice.
    active = re.fullmatch(r"(?:the )?(cohort|sample|analysis) (included|excluded) (.+)", s)
    if active:
        return active[2], active[3], active[1]
    passive = re.fullmatch(r"(.+) (?:was|were) (included in|excluded from) the (cohort|sample|analysis)", s)
    if passive:
        return passive[2].split()[0], passive[1], passive[3]
    return None


def _equivalent_method(claim, quote):
    """Return a conclusive wording match or eligibility mismatch; leave other paraphrases undecided."""
    c = _method_statement(claim)
    q = _method_statement(quote) if c else None
    if c and q:
        if c[0] in {"included", "excluded"} and q[0] in {"included", "excluded"}:
            return c == q
        if c[:2] == q[:2] and (not c[2] or c[2] == q[2]):
            return True
    return None


def _endpoint(sentence):
    statement = re.search(r"\b(primary|secondary) (?:endpoint|outcome(?: measure)?) "
                          r"(?:was defined as|was|is) (.+)$",_plain(sentence))
    if statement:
        value = re.sub(r"\bdeaths?\b","mortality",statement[2])
        return statement[1],tuple(word for word in re.findall(r"[\w.%+\-]+",value) if word not in {"a","an","the"})
    return None


def _canonical(store, project, draft):
    """Independent rendering uses checked aggregates and the locked plan; never index manuscript prose as evidence."""
    versions, analysis, records, rows = manuscript._pinned(store,project,draft)
    version = versions[-1]
    clinical = project["study_type"] == study_types.CLINICAL
    reported = set()
    estimate = None
    if clinical:
        sections = clinical_manuscript.draft_text(version, analysis, records, rows, versions, draft["software"])
        primary = interpreter._clinical_summary(analysis,analysis_target.clinical_estimand(version),analysis_target.clinical_ratio(version))
    else:
        reported = {manuscript_text.method_details(field=key,value=value) for key,value in draft["methods_details"].items() if value}
        sections = manuscript_text.draft_text(version, analysis, records, rows, None, versions,
                                              draft["software"], draft["methods_details"])
        outcome = next(o for o in analysis["outcomes"] if o["role"] == "primary")
        test = lab_analysis._main_test(outcome) or {}
        primary = interpreter._lab_summary(analysis, version["design"], outcome, test)
        if analysis["data_kind"] == "real" and test.get("effect") is not None and outcome.get("effect_unit"):
            estimate = {"value": Decimal(interpreter._number(test["effect"])), "unit": outcome["effect_unit"],
                        "interaction": test.get("contrast") == "interaction" and bool(test.get("interaction_context")),
                        "quote": primary["effect"]}
    facts = []
    labels = {"results":"Saved analysis", "abstract":"Saved analysis and locked design", "figures":"Saved figure plan",
              "discussion":"Study design and recorded limitations", "methods":"Locked methods and analysis",
              "introduction":"Locked study question"}
    for section, paragraphs in sections.items():
        for paragraph in paragraphs:
            if manuscript_text.CITATION.search(paragraph):
                continue
            if paragraph in reported:
                # Confirm the attribution only. Additional assertions in the author's
                # free text cannot supply independent support for a scientific finding.
                first, _ = next(_split(paragraph))
                facts.append((section,AUTHOR_METHOD,first,paragraph))
                continue
            for sentence, _ in _split(paragraph):
                facts.append((section, labels[section], sentence, paragraph))
    if not draft["citations"]:
        empty = "No included papers are cited in this draft."
        facts.append(("references","Saved citation metadata",empty,empty))
    for citation in draft["citations"]:
        record = records[citation["pmid"]]
        reference = manuscript_text.reference_text(record, draft["citation_style"], citation["number"])
        facts.append(("references", "Saved citation metadata", reference, reference))
    facts.extend(("results",SAVED_PRIMARY,s,s) for s in primary.values())
    return facts, estimate


def _primary_point_label(claim, estimate):
    """Check a single point estimate explicitly attributed to this draft's locked primary contrast."""
    match = PRIMARY_POINT.fullmatch(" ".join(claim.strip().rstrip(".").replace("−","-").split()))
    if not match or match["unit"] != estimate["unit"] or (match["contrast"].lower() == "interaction" and not estimate["interaction"]):
        return None
    stated = manuscript_text._normal_number(match["number"])
    saved = estimate["value"]
    if stated is None or not stated.is_finite() or not saved.is_finite():
        return None
    if abs(stated.as_tuple().exponent) > 100 or abs(stated.adjusted()) > 100:
        return None
    if stated == saved and stated.as_tuple().exponent >= saved.as_tuple().exponent:
        return "supported"
    # The manuscript and displayed evidence can use different decimal precision.
    # Only resolve rounding locally if the possible values agree or are disjoint.
    stated_half = Decimal(1).scaleb(stated.as_tuple().exponent) / 2
    saved_half = Decimal(1).scaleb(saved.as_tuple().exponent) / 2
    difference = abs(stated - saved)
    if difference + saved_half < stated_half:
        return "supported"
    if difference > stated_half + saved_half:
        return "contradicted"
    return None


def _rule(claim, clinical):
    plain = _plain(claim)
    if clinical and CAUSAL.search(plain) and not re.search(r"\b(?:cannot|does not|did not|insufficient to|unable to)\b.{0,12}\b(?:establish|show|infer|prove|cause)",plain):
        return "An observational analysis cannot establish this causal conclusion."
    if NULL.search(plain) and re.search(r"non.?significant|not significant|failed to reject|inconclusive",plain):
        return "A non-significant comparison cannot establish equivalence or absence of an effect."
    if SUBGROUP.search(plain):
        return "This subgroup conclusion requires direct evidence for the relevant contrast."
    return ""


def inspect_page(ctx,args):
    from . import writing_target
    draft, selected = writing_target.selected(ctx)
    items = entries(draft,selected)
    page = args.get("page",1)
    pages = max(1,(len(items) + PAGE_SIZE-1)//PAGE_SIZE)
    if page > pages:
        raise ValueError("Choose an existing claim page.")
    facts, estimate = _canonical(ctx.store,ctx.project,draft)
    paragraphs = {p["id"]:p["text"] for s in draft["sections"] for p in s["paragraphs"]}
    clinical = ctx.project["study_type"] == study_types.CLINICAL
    output = []
    @lru_cache(maxsize=256)
    def cleared(passage):
        return writing_target.safe_text(ctx,draft,passage)

    for item in items[(page-1)*PAGE_SIZE:page*PAGE_SIZE]:
        claim = item["text"]
        section = item["section_id"]
        # Re-render the original source before screening, but never put local details into a tool result.
        exact = next((source for key,source,s,original in facts if key == section and s == claim
                      and original == paragraphs[item["paragraph_id"]]), "")
        # An isolated following sentence can be a bare name or chart detail whose
        # identifying context occurred earlier in the paragraph.
        allowed = len(claim) <= 3000 and cleared(paragraphs[item["paragraph_id"]]) and cleared(claim)
        status, reason, candidates = "review", "", []
        source_quote = None
        if not allowed:
            status,reason = (("supported",AUTHOR_REASON if exact == AUTHOR_METHOD else EXACT)
                             if exact and not item["pmids"] else ("unsupported",PRIVATE))
            claim = LOCAL
        elif (not item["pmids"] or OWN_STUDY.search(claim)) and (restriction := _rule(claim,clinical)):
            status,reason = "unsupported",restriction
        elif not item["pmids"] and exact:
            status,reason = "supported", AUTHOR_REASON if exact == AUTHOR_METHOD else EXACT
        elif (estimate and not item["pmids"] and not item["compound"] and len(estimate["quote"]) <= 1800 and cleared(estimate["quote"])
              and (point_label := _primary_point_label(claim, estimate))):
            status = point_label
            reason = ("The stated point estimate agrees with the saved primary comparison." if status == "supported"
                      else "The stated point estimate differs from the saved primary comparison.")
            source_quote = estimate["quote"]
            exact = SAVED_PRIMARY
        elif not item["pmids"] or OWN_STUDY.search(claim):
            scored = []
            for key,source,s,original in facts:
                if source == AUTHOR_METHOD and (section != "methods" or not claim.startswith("The researcher recorded ")):
                    continue
                if ((len(s) <= 1800 and key != "references") and (score := _candidate_score(claim,s)) >= .34
                        and cleared(original) and cleared(s)):
                    scored.append((score,source,s))
            candidates = [{"source":source,"quote":s} for _,source,s in sorted(set(scored),reverse=True)[:3]]
        output.append({"anchor":item["anchor"], "section":section, "text":claim, "pmids":item["pmids"] if allowed else [],
                       "compound":item["compound"], "label":status,
                       "reason":reason, "source":exact if source_quote or status == "supported" else "",
                       **({"source_quote":source_quote} if source_quote else {}), "candidates":candidates})
    return ("patient_aggregate" if clinical else "lab_aggregate"), {"page":page, "pages":pages, "claims":output}


def open_paper(ctx,args):
    from . import writing_target
    draft,selected = writing_target.selected(ctx)
    if args["pmid"] not in {pmid for item in entries(draft,selected) for pmid in item["pmids"]}:
        raise ValueError("Open a paper cited in the selected manuscript text.")
    literature._reference(ctx,args["pmid"])
    part = args["part"]
    passages = []
    if part == "full_text":
        try:
            paper = literature.read_full_text(ctx, {"pmid_or_pmcid":args["pmid"],"section":args.get("section","")})
            passages = [_passage(s["location"],s["text"],3000) for s in paper["sections"]]
            passages.extend(c for s in paper["sections"] for c in s["cells"] if len(c["text"]) < 512)
        except (OSError, ValueError):
            pass
    if not any(p["text"] for p in passages):
        part = "abstract"
        try:
            passages = literature.abstract_passages(ctx, args["pmid"])
            if len(passages) > 20:
                passages = [*passages[:19], {"location":"Abstract","text":" ".join(p["text"] for p in passages[19:])}]
        except (OSError, ValueError):
            passages = []
    return {"pmid":args["pmid"], "part":part, "passages":[p for p in passages if p["text"]][:20]}


def _passage(location, text, limit):
    # The literature cache bounds its strings. A quote must never stop at a truncated qualifier.
    if len(text) >= limit:
        complete = list(re.finditer(r"[.!?](?=\s)",text))
        text = text[:complete[-1].end()] if complete else ""
    return {"location":location,"text":text}


def _review(item, decision, receipts, *, page_receipt=None):
    label, reason, evidence = decision["label"], decision["reason"], decision["evidence"]
    if not reason.strip():
        raise ValueError("Explain the decision and identify what is missing for partial support.")
    papers = set()
    project_evidence = False
    if item["pmids"]:
        opened = {r["value"]["pmid"] for r in receipts.values() if r["tool"] == PAPER}
        if set(item["pmids"]) - opened:
            raise ValueError("Open each citation before assigning a label.")
    resolved = []
    passage_refs = set()
    for entry in evidence:
        rec = receipts.get(entry["receipt"], {})
        index = re.fullmatch(r"@([1-9]\d?)", entry["quote"])
        if rec.get("tool") == PAPER:
            if rec["value"]["pmid"] not in item["pmids"]:
                raise ValueError("Cite a read of the paper attached to this claim.")
            source = rec["value"]
            # Optional short reference to one complete passage in this exact read.
            if index:
                n = int(index[1])
                if n > len(source["passages"]) or len(source["passages"][n-1]["text"]) > 1800:
                    raise ValueError("Select a complete short passage in the cited paper receipt.")
                entry = {**entry, "quote":source["passages"][n-1]["text"]}
            positions = [n for n,p in enumerate(source["passages"],1) if _full_quote(entry["quote"],p["text"])]
            if not positions:
                raise ValueError("Quote the complete source sentence or table cell with its qualifiers.")
            papers.add(source["pmid"])
        else:
            if rec.get("tool") != PAGE or (page_receipt and entry["receipt"] != page_receipt):
                raise ValueError("Use the evidence for this claim page.")
            row = next((c for c in rec["value"]["claims"] if c["anchor"] == item["anchor"]),None)
            if not row:
                raise ValueError("Use the evidence for this claim's anchor.")
            candidates = row.get("candidates",[])
            if index and int(index[1]) <= len(candidates):
                entry = {**entry,"quote":candidates[int(index[1])-1]["quote"]}
            positions = [n for n,c in enumerate(candidates,1) if entry["quote"] == c["quote"]]
            if not positions:
                raise ValueError("Use this page's receipt and @N for a numbered independent source candidate on this anchor.")
            project_evidence = True
        passage_refs.update((entry["receipt"], str(n)) for n in positions)
        resolved.append(entry)
    evidence = resolved
    endpoint = _endpoint(item["text"])
    if endpoint and label in ("supported","partially_supported") and evidence and any(
            _endpoint(e["quote"]) != endpoint for e in evidence):
        # Repeating the phrase "primary endpoint" cannot validate a different clinical outcome.
        label = "unsupported"
        reason = "The cited passage does not establish the stated endpoint with its role and qualifiers."
    if label in ("supported","citation_mismatch") and papers != set(item["pmids"]):
        raise ValueError("Check every paper cited by this claim.")
    if label == "citation_mismatch" and not papers:
        raise ValueError("Citation mismatch requires a cited paper.")
    if label in ("supported","partially_supported") and OWN_STUDY.search(item["text"]) and not project_evidence:
        raise ValueError("A cited publication cannot establish what happened in the researcher's own study.")
    if label != "unsupported" and not evidence:
        raise ValueError("This label requires source evidence.")
    quote = " ".join(e["quote"] for e in evidence)
    if label == "supported" and not all(_supports(item["text"],e["quote"]) for e in evidence):
        raise ValueError("The quote does not verify the complete claim. Use contradicted for an explicit conflicting "
                         "result, citation_mismatch for a different subject in a cited paper, or unsupported if "
                         "the available sources do not establish it. Cite a different passage only if it verifies the claim.")
    if label == "partially_supported":
        claim = item["text"]
        if (_quantities(claim) or CAUSAL.search(claim) or NULL.search(claim) or SUBGROUP.search(claim)) and not any(
                _supports(claim,e["quote"]) for e in evidence):
            raise ValueError("An unverified estimate, causal assertion or subgroup effect requires a blocking label.")
        if not any(bool(NEGATIVE.search(claim)) == bool(NEGATIVE.search(e["quote"])) for e in evidence):
            raise ValueError("A passage with opposite polarity cannot partly support this claim.")
        if (not re.search(r"missing|unclear|unconfirmed|unverified|not (?:report|support|establish|stud|shown)|"
                          r"lack|unavailable|only|insufficient|does not",reason,re.I) or
                not _words(reason) & _words(item["text"]) or not any(
                    _candidate_score(item["text"],e["quote"]) >= .42 for e in evidence)):
            raise ValueError("Identify the supported part and the specific assertion still missing evidence. "
                             "If the passage addresses a different subject, use citation_mismatch for a cited "
                             "paper or unsupported for a saved project source.")
    if label == "contradicted" and _plain(item["text"]) == _plain(quote):
        raise ValueError("The quoted passage repeats the claim without contradicting it.")
    # Addresses refer to the selected evidence. Their digits must never
    # license an unrelated scientific number in the explanation.
    def checked_passage(match):
        receipt, position = match.groups()
        if not any(p == position and (not receipt or r == receipt) for r,p in passage_refs):
            raise ValueError("Use the passage address of the evidence selected for this claim.")
        return "the selected passage"

    prose = re.sub(r"(?<!\w)(?:(r\d+)\s+)?@(\d+)(?!\w|\.\d)", checked_passage, reason)
    prose = re.sub(r"(?<![\w.])" + re.escape(item["anchor"]) + r"(?!\w|\.\d)", "the claim", prose)
    claim_record = {"value": item["text"]}
    if page_receipt:
        claim_record["id"] = page_receipt
    validation.check_numbers(prose, [claim_record, *({"id":e["receipt"], "value":e["quote"]} for e in evidence)])
    return {"anchor":item["anchor"],"label":label,"reason":reason,
            "evidence":[{"receipt":e["receipt"], "quote":e["quote"]} for e in evidence]}


def _full_quote(quote, passage):
    if not quote:
        return False
    return any((not passage[:match.start()].strip() or re.search(r"[.!?;]\s+$",passage[:match.start()]))
               and (not passage[match.end():].strip() or (quote[-1] in ".!?;" and passage[match.end()].isspace()))
               for match in re.finditer(re.escape(quote),passage))


def _supports(claim, quote):
    c, q = _plain(claim), _plain(quote)
    if (endpoint := _endpoint(c)) and _endpoint(q) != endpoint:
        return False
    method_match = _equivalent_method(c,q)
    if method_match is not None:
        return method_match
    if _quantities(c):
        # A shared number and the word "mean" cannot ground a different outcome.
        # Keep the outcome, time, unit and adjustment terms in a quantitative claim.
        neutral = {"reported","showed","found","estimated","estimate","our","we","analysis","result","results"}
        claimed_terms = _words(re.sub(r"\bci\b","confidence interval",c)) - neutral
        quoted_terms = _words(re.sub(r"\bci\b","confidence interval",q))
        if not claimed_terms <= quoted_terms:
            return False
    # When a source gives several quantities, find the clause that pairs this number
    # with the stated endpoint. An incidental match elsewhere in the passage is insufficient.
    if _quantities(c) and len(_quantities(q)) > len(_quantities(c)):
        parts = re.split(r";|,?\s+(?:and|whereas|while|versus|vs\.?)\s+|\s+\(", q)
        return len(parts) > 1 and any(_quantities(p) and _supports(c,p) for p in parts)
    arms = r"\b(?:placebo|control|treated|untreated|exposed|unexposed|intervention|comparison)\b"
    claimed = re.findall(arms,c)
    mentioned = iter(re.findall(arms,q))
    order = all(any(g == arm for g in mentioned) for arm in claimed)
    return (order and _supported_numbers(c,q) and bool(NEGATIVE.search(c)) == bool(NEGATIVE.search(q))
            and _signals(c) <= _signals(q) and _candidate_score(c,q) >= .42
            and (not CAUSAL.search(c) or bool(CAUSAL.search(q)))
            and (not NULL.search(c) or bool(NULL.search(q)))
            and (not SUBGROUP.search(c) or bool(SUBGROUP.search(q))))


def _verbatim_evidence(item, receipts, *, reworded=False):
    # Require the full statement in every cited paper. Own-study results and
    # paraphrases still need independent assessment.
    if (not item["pmids"] or item.get("compound") or OWN_STUDY.search(item["text"])
            or QUALIFIED.search(manuscript_text.CITATION.sub("", item["text"])) or CAUSAL.search(item["text"])
            or NULL.search(item["text"]) or SUBGROUP.search(item["text"])):
        return []
    cited = set(item["pmids"])
    matches = {}
    sentence = re.sub(r"\s+([.,;:!?])", r"\1", manuscript_text.CITATION.sub("",item["text"])).strip()
    if not sentence.endswith((".","!","?")):
        return []
    pattern = re.compile(r"\s+".join(re.escape(word) for word in sentence.split()))
    for rid, paper in receipts.items():
        if paper["tool"] == PAPER and paper["value"]["pmid"] in cited:
            for passage in paper["value"]["passages"]:
                text = passage["text"]
                match = next((m for m in pattern.finditer(text) if
                              (not text[:m.start()].strip() or re.search(r"[.!?]\s+$",text[:m.start()]))
                              and (m.end() == len(text) or text[m.end()].isspace())),None)
                if match and len(match[0]) <= 1800:
                    matches[paper["value"]["pmid"]] = {"receipt":rid, "quote":match[0]}
                    break
                if reworded:
                    same = next((s for s in re.split(r"(?<=[.!?])\s+",text) if 0 < len(s) <= 1800
                                 and _equivalent_method(sentence,s)), None)
                    if same:
                        matches[paper["value"]["pmid"]] = {"receipt":rid, "quote":same}
                        break
    return list(matches.values()) if cited == matches.keys() else []


def _saved_page_decisions(receipts, page_ref):
    return {d["anchor"]:d for receipt in receipts.values() if receipt["tool"] == ASSESS
            and receipt.get("arguments",{}).get("page_receipt") == page_ref
            for d in receipt["value"]["decisions"]}


def assess(ctx,args):
    rec = (ctx.evidence or {}).get(args["page_receipt"],{})
    if rec.get("tool") != PAGE:
        raise ValueError("Read the manuscript claim page first.")
    pending = {c["anchor"]:c for c in rec["value"]["claims"] if c["label"] == "review"}
    supplied = {d["anchor"]:d for d in args["assessments"]}
    # A model can repeat a locally checked point estimate when assessing adjacent
    # claims. Only the page's own comparison establishes that decision and proof.
    verified_points = {c["anchor"] for c in rec["value"]["claims"] if c.get("source_quote")}
    if supplied.keys() - pending.keys() - verified_points or len(supplied) != len(args["assessments"]):
        raise validation.ReportProblems(["Supply each assessed claim exactly once, using an anchor from this page."])
    # A page repair may submit only the outstanding anchors. Reuse decisions only
    # from checked receipts bound to this exact manuscript page within the run.
    decisions = _saved_page_decisions(ctx.evidence, args["page_receipt"])
    previously_checked = len(decisions)
    remaining = {}
    for anchor,item in pending.items():
        if anchor in decisions:
            continue
        decision = supplied.get(anchor)
        matches = _verbatim_evidence(item, ctx.evidence, reworded=decision is not None)
        if matches:
            decision = {"label":"supported", "reason":"The cited passage reports the same statement.", "evidence":matches}
        if decision is None:
            remaining[anchor] = "Assess this unresolved claim."
            continue
        try:
            decisions[anchor] = _review(item, decision, ctx.evidence, page_receipt=args["page_receipt"])
        except validation.ReportProblems:
            remaining[anchor] = "Use only numbers and references from this claim and its selected evidence in the reason."
        except ValueError as error:
            remaining[anchor] = str(error)
    if remaining and len(decisions) == previously_checked:
        raise validation.ReportProblems([f"claim {anchor}: {problem}" for anchor,problem in remaining.items()])
    return rec["data_class"], {"page":rec["value"]["page"], "decisions":[decisions[a] for a in pending if a in decisions],
                               "remaining":remaining}


def _assessed_pages(receipts):
    # Parallel calls on the same page can finish out of order. Prefer the
    # assessment with the greatest coverage when selecting a receipt to report.
    best = {}
    for receipt in receipts.values():
        if receipt["tool"] == ASSESS:
            page = receipt["value"]["page"]
            if page not in best or len(receipt["value"]["decisions"]) >= len(best[page]["value"]["decisions"]):
                best[page] = receipt
    return best


def prepare_synthesis(receipts):
    pages = {r["value"]["page"]:(ref,r["value"]) for ref,r in receipts.items() if r["tool"] == PAGE}
    total = max((value["pages"] for ref,value in pages.values()),default=1)
    reads = [{"name":PAGE,"arguments":{"page":p,"step_note":"Read the remaining manuscript claims."}}
             for p in range(1,total+1) if p not in pages]
    if reads:
        return reads
    cited = {pmid for _,page in pages.values() for c in page["claims"] for pmid in c["pmids"]}
    opened = {r["value"]["pmid"] for r in receipts.values() if r["tool"] == PAPER}
    if cited - opened:
        return [{"name":PAPER,"arguments":{"pmid":pmid,"part":"abstract",
                                           "step_note":"Open the paper cited in the saved manuscript."}}
                for pmid in sorted(cited-opened)]
    assessed = _assessed_pages(receipts)
    automatic, problems = [], []
    for number,(ref,page) in sorted(pages.items()):
        assessment = assessed.get(number)
        if assessment:
            remaining = assessment["value"].get("remaining", {})
            if not remaining:
                continue
            ref = assessment["arguments"]["page_receipt"]
            page = receipts[ref]["value"]
        else:
            remaining = {}
        pending = [c for c in page["claims"] if c["label"] == "review"]
        if not pending:
            continue
        # Several assessments of one page can arrive in the same model turn.
        # Recover their combined coverage before asking the model for repairs.
        saved = _saved_page_decisions(receipts, ref)
        unresolved = [c for c in pending if c["anchor"] not in saved and not _verbatim_evidence(c,receipts)]
        if unresolved:
            problems.append(f"Call {ASSESS} once with page_receipt {ref}. Decide each of these anchors using the "
                            "specified source choices. An @N expands to the full quote. Check its meaning before labelling.")
            for item in unresolved:
                choices = []
                if item.get("candidates"):
                    candidates = item["candidates"]
                    option = f"{ref} @1" + (f" through @{len(candidates)}" if len(candidates)>1 else "")
                    option += " from this anchor's saved analysis or design"
                    if not any(_supports(item["text"], c["quote"]) for c in candidates):
                        option += ". None verifies the full claim. Cite a conflicting result as contradicted or explain what lacks support"
                    choices.append(option)
                for rid,read in receipts.items():
                    if read["tool"] != PAPER or read["value"]["pmid"] not in item["pmids"]:
                        continue
                    # Rank accessible passages to locate evidence only. The model must
                    # still judge attribution, contradiction and substantive support.
                    passages = read["value"]["passages"]
                    ranked = sorted(((_candidate_score(item["text"],p["text"]),n) for n,p in enumerate(passages,1)
                                     if len(p["text"]) <= 1800),reverse=True)
                    if ranked:
                        matches = ", ".join("@"+str(n) for _,n in ranked[:2])
                        option = f"cited paper {rid}, inspect {matches}"
                        if not any(_supports(item["text"], passages[n-1]["text"]) for _,n in ranked[:2]):
                            option += ". Neither a shared topic nor a shared word verifies the claim. Check for a different subject, a contrary result, or missing evidence"
                        choices.append(option)
                source = "; ".join(choices) if choices else "no independent source available; use unsupported with an empty evidence list"
                repair = remaining.get(item["anchor"], "")
                problems.append(f"{item['anchor']}: {source}. {repair}".rstrip())
        else:
            automatic.append({"name":ASSESS,"arguments":{"page_receipt":ref,"assessments":[],
                              "step_note":"Collect the verified decisions for this claim page."}})
    if automatic:
        return automatic
    if problems:
        raise validation.ReportProblems(problems)
    return []


def _completed(report, receipts):
    used = validation.checked_receipts(report["receipts"],receipts)
    pages = {r["value"]["page"]:r for r in used if r["tool"] == PAGE}
    if (1 not in pages or set(pages) != set(range(1,pages[1]["value"]["pages"]+1))
            or len(pages) != sum(r["tool"] == PAGE for r in used)):
        raise ValueError("Review every claim page before reporting.")
    answers = {r["value"]["page"]:r for r in used if r["tool"] == ASSESS}
    if set(answers) - set(pages) or len(answers) != sum(r["tool"] == ASSESS for r in used):
        raise ValueError("Select one assessment per reviewed claim page.")
    return _rulings(pages,answers.values(),receipts)


def _rulings(pages, answers, receipts, *, partial=False):
    output = []
    rulings = {(answer["value"]["page"], decision["anchor"]):(answer,decision)
               for answer in answers for decision in answer["value"]["decisions"]}
    for num, page in sorted(pages.items()):
        for row in page["value"]["claims"]:
            refs = [page["id"]]
            evidence = []
            if row["label"] == "review":
                key = (num,row["anchor"])
                if key not in rulings:
                    if partial:
                        continue
                    raise ValueError("All non-verbatim claims require an assessment.")
                answer, decision = rulings[key]
                label,reason = decision["label"],decision["reason"]
                refs.append(answer["id"])
                for proof in decision["evidence"]:
                    ref = receipts[proof["receipt"]]
                    if ref["tool"] == PAPER:
                        source = "PMID " + ref["value"]["pmid"] + " · " + next(
                            p["location"] for p in ref["value"]["passages"] if _full_quote(proof["quote"],p["text"]))
                    else:
                        source = next(c["source"] for c in row["candidates"] if c["quote"] == proof["quote"])
                    if ref["id"] not in refs:
                        refs.append(ref["id"])
                    evidence.append({"source":source, "quote":proof["quote"]})
            else:
                label,reason = row["label"],row["reason"]
                if row["source"]:
                    evidence.append({"source":row["source"],"quote":row.get("source_quote", row["text"])})
            output.append({"anchor":row["anchor"],"label":label,"reason":reason,"evidence":evidence,"receipts":refs})
    return output


def decisions(run, draft, section_ids=None, *, include_known=False):
    if run.get("name") != NAME:
        return []
    receipts = {r["id"]:r for r in run["receipts"]}
    if run["status"] == "done":
        rulings = _completed(run["output"],receipts)
    elif include_known:
        # A stopped or capped check may already have validated a blocking finding.
        # Only a complete run can certify coverage; individual receipts can still block.
        pages = {r["value"]["page"]:r for r in receipts.values() if r["tool"] == PAGE}
        answers = (r for r in receipts.values() if r["tool"] == ASSESS)
        rulings = (d for d in _rulings(pages,answers,receipts,partial=True) if d["label"] in BLOCKING)
    else:
        return []
    originals = {e["anchor"]:e for e in entries(draft)}
    result = []
    for decision in rulings:
        if section_ids is not None and decision["anchor"].split(".",1)[0] not in section_ids:
            continue
        item = originals[decision["anchor"]]
        evidence = decision["evidence"]
        result.append({**decision, **{k:item[k] for k in ("text","section_id","paragraph_id")}, "analysis_id":draft["run_id"],
                       "receipt_tools":{key:receipts[key]["tool"] for key in decision["receipts"]},
                       "source":" · ".join(e["source"] for e in evidence),
                       "quote":" ".join(e["quote"] for e in evidence)})
    return result


def tool_definitions():
    evidence = obj({"receipt":text(24,1), "quote":text(1800,1)})
    decision = obj({"anchor":text(90,1),"label":choice(*LABELS),"reason":text(400,1),"evidence":array(evidence,5)})
    return (_tool(PAGE,"Inspect a page of the requested draft. Exact source matches are marked locally. Review other claims against independent sources.",
                  {"page":PAGE_NUMBER},obj({"page":PAGE_NUMBER,"pages":PAGE_NUMBER,"claims":array(FREE_OBJECT,PAGE_SIZE)}),
                  inspect_page,AGGREGATES,.3,optional=("page",)),
            _tool(PAPER,"Open the cited PMID. If full text is unavailable, the receipt identifies the retrieved abstract. Reuse a paper receipt across claim pages.",
                  {"pmid":PMID, "part":choice("abstract","full_text"),"section":text(160)},
                  obj({"pmid":PMID,"part":choice("abstract","full_text"),"passages":array(obj({"location":text(400),"text":text(16000)}),20)}),
                  open_paper,PUBLIC,1,optional=("section",)),
            _tool(ASSESS,"Assess unresolved claims on one page. Omit complete verbatim matches. On repair send only remaining anchors. For a saved source set evidence.receipt to page_receipt and evidence.quote to @1 for this anchor's first candidate, @2 for its second, etc. For cited papers use that paper's receipt and passage @N. Verbatim quotes are also accepted.",
                  {"page_receipt":text(24,1),"assessments":array(decision,PAGE_SIZE)},
                  obj({"page":PAGE_NUMBER,"decisions":array(FREE_OBJECT,PAGE_SIZE),"remaining":FREE_OBJECT}),assess,AGGREGATES,.1))


def synthesis_evidence(receipts):
    """Give the final writer a compact index of the already checked claim decisions."""
    pages = {r["value"]["page"]: r for r in receipts.values() if r["tool"] == PAGE}
    answered = _assessed_pages(receipts)
    required, outcomes = [], set()
    for number, page in sorted(pages.items()):
        assessment = answered.get(number)
        if assessment and (ref := assessment.get("arguments", {}).get("page_receipt")):
            page = receipts[ref]
        required.append(page["id"])
        labels = {}
        if assessment:
            required.append(assessment["id"])
            labels = {d["anchor"]: d["label"] for d in assessment["value"]["decisions"]}
        for item in page["value"]["claims"]:
            outcomes.add(labels.get(item["anchor"], item["label"]))
    return {"required_report_receipts": required, "assessment_outcomes": sorted(outcomes)}


def synthesis_schema(schema, receipts):
    required = synthesis_evidence(receipts)["required_report_receipts"]
    if required:
        refs = schema["properties"]["receipts"]
        refs["items"] = choice(*required)
        refs["description"] = "Include each required manuscript page and complete assessment exactly once."
    return schema


def _validate(report,receipts):
    problems = []
    used = [receipts[r] for r in report["receipts"] if r in receipts]
    pages = {}
    assessments = {}
    for receipt in used:
        if receipt["tool"] not in {PAGE, ASSESS}:
            continue
        target = pages if receipt["tool"] == PAGE else assessments
        page = receipt["value"]["page"]
        if page in target:
            problems.append(f"page {page}: select only one {receipt['tool']} receipt.")
        target[page] = receipt
    page_count = max((r["value"]["pages"] for r in receipts.values() if r["tool"] == PAGE), default=1)
    for page in range(1,page_count+1):
        if page not in pages:
            problems.append(f"page {page}: read and cite its manuscript claim page.")
        else:
            expected = {row["anchor"] for row in pages[page]["value"]["claims"] if row["label"] == "review"}
            answered = {row["anchor"] for row in assessments[page]["value"]["decisions"]} if page in assessments else set()
            if expected != answered:
                problems.append(f"page {page}: assess its pending claims and cite the complete assessment.")
    for page in assessments.keys() - pages.keys():
        problems.append(f"page {page}: cite the claim page for its assessment.")
    opened = {r["value"]["pmid"] for r in receipts.values() if r["tool"] == PAPER}
    for page,receipt in pages.items():
        cited = {pmid for claim in receipt["value"]["claims"] for pmid in claim["pmids"]}
        if cited-opened:
            problems.append(f"page {page}: open every manuscript citation before completing the review.")
    return problems


SPEC = runtime.AgentSpec(NAME,"1",
    "Review every page of the requested manuscript, including human-written claims. On your first turn return ready_for_synthesis=true. "
    "The runtime will inspect pages and open cited abstracts for you. When it lists remaining anchors, assess them page by page; call independent page assessments together. "
    "Open each distinct cited PMID once. Start with the abstract; consult full text for details the abstract omits. Reuse the receipt on later pages. "
    "Look for the specific sentence reporting each claim, including faithful paraphrases. When it contains the claim, the default is supported. "
    "Use its complete passage index (quote='@1' for the first passage) or copy the complete sentence. "
    "Explain the substantive agreement or discrepancy briefly. Put source addresses in the evidence field. "
    "For project evidence use the page receipt and @N for the matching candidate in that claim's own candidates list. "
    "If the claim attributes findings to the researcher's own study and cites a paper, verify both independent sources. "
    "Check context, group, comparator, direction, units, each number and every part of a compound statement. "
    "Apply supported only for complete support; partially_supported needs evidence and an explanation of what is missing. "
    "Use contradicted with the contradicting quote, citation_mismatch if the read source does not support attribution, otherwise unsupported. "
    "If source access fails, state what is missing. Never infer a protected estimate, causation or subgroup effect. "
    "Call assess_manuscript_claims for each page requiring decisions. For a repair submit only the remaining anchors on that page. "
    "Omit simple complete verbatim claims from the assessments array. "
    "For paraphrases and qualified, compound or own-study claims supply explicit decisions. For the final report, "
    "copy required_report_receipts from the checked claim index. It includes both the manuscript page and its assessment.",
    (PAGE,PAPER,ASSESS), obj({"headline":choice(HEADLINE),"receipts":RECEIPTS}), model_tier="fast", synthesis_tier="strong",
    prepare_synthesis=prepare_synthesis, synthesize_after=(PAGE,PAPER,ASSESS), synthesis_evidence=synthesis_evidence,
    synthesis_schema=synthesis_schema, validate_output=_validate)
