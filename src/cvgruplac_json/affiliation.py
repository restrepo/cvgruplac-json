"""Resolve institutional affiliations from original, year-eligible evidence."""

import re
import unicodedata
from copy import deepcopy

GROUP_INSTITUTIONS = "gruplac institutions"
THESIS_INSTITUTION = "gruplac thesis"


def norm(name):
    decomposed = unicodedata.normalize("NFKD", name or "").casefold()
    unaccented = "".join(c for c in decomposed if not unicodedata.combining(c))
    return " ".join(re.findall(r"[^\W_]+", unaccented))


def ror(affiliation):
    identities = [entry.get("id") for entry in affiliation.get("external_ids") or [] if entry.get("source") == "ror"]
    root_ror = affiliation.get("ror")
    identities.append(root_ror.get("id") if isinstance(root_ror, dict) else root_ror)
    identity = affiliation.get("id")
    if isinstance(identity, str) and (re.fullmatch(r"0[0-9a-z]{8}", identity, re.I) or "ror.org/" in identity):
        identities.append(identity)
    return {value.rstrip("/").rsplit("/", 1)[-1].lower() for value in identities if isinstance(value, str) and value}


def names(affiliation):
    provenance = affiliation.get("gruplac") or {}
    aliases = affiliation.get("aliases") or []
    if isinstance(aliases, str):
        aliases = [aliases]
    values = [affiliation.get("name"), *(provenance.get("names") or []), *aliases]
    return {normalized for value in values if isinstance(value, str) and (normalized := norm(value))}


def is_group(affiliation):
    return any(entry.get("type") == "group" for entry in affiliation.get("types") or []) or (
        (affiliation.get("gruplac") or {}).get("provenance") == "gruplac members"
    )


def match(left, right):
    group = is_group(left)
    if group != is_group(right):
        return False
    if group and left.get("id") and right.get("id"):
        return left["id"] == right["id"]
    left_ror, right_ror = ror(left), ror(right)
    if left_ror and right_ror:
        return bool(left_ror & right_ror)
    return bool(names(left) & names(right))


def unique(items):
    selected = []
    for item in sorted(items, key=lambda item: not bool(ror(item))):
        if not any(match(item, previous) for previous in selected):
            selected.append(item)
    return selected


def institutions(items):
    return [item for item in items if not is_group(item) and (names(item) or ror(item))]


def resolve(cv, gr, eligible=True):
    """Evaluate a group against the original CvLAC evidence for one author."""
    cv, gr = deepcopy(cv), deepcopy(gr)
    groups = [item for item in cv + (gr if eligible else []) if is_group(item)]
    c = institutions(cv)
    g = unique(institutions(gr)) if eligible else []
    if len(g) == 1:
        selected, rule = g, "single_group_institution"
    else:
        hits = []
        for original in c:
            matched = [candidate for candidate in g if match(original, candidate)]
            if not matched:
                continue
            with_ror = [candidate for candidate in matched if ror(candidate)]
            hits.append(with_ror[0] if len(with_ror) == 1 and not ror(original) else original)
        selected, rule = (hits, "intersection") if hits else (c, "cvlac_retained")
    return {
        "affiliations": unique(groups) + unique(selected),
        "rule": rule,
        "evidence": {"cvlac": cv, "gruplac": gr, "eligible": eligible},
    }


def resolve_groups(cv, group_evidence, *, missing_affiliations=False):
    """Use the same original CvLAC evidence for each eligible group."""
    if cv is None:
        status = "missing_affiliations" if missing_affiliations else "unavailable"
    else:
        status = "available" if institutions(cv) else "empty"
    decisions = {group: resolve(cv or [], evidence) for group, evidence in sorted(group_evidence.items())}
    for decision in decisions.values():
        multiple_institutions = len(unique(institutions(decision["evidence"]["gruplac"]))) > 1
        decision["unresolved"] = multiple_institutions and cv is None
    selected = unique(item for decision in decisions.values() for item in decision["affiliations"])
    return {"affiliations": selected if decisions else unique(cv or []), "cvlac_status": status, "decisions": decisions}


def is_group_member(group, year, periods):
    return str(year).isdigit() and any(candidate == group and start <= int(year) <= end for candidate, start, end in periods)


def group_evidence(gruplac, rec, periods, year):
    group = gruplac.get("col") or gruplac["nro"]
    if not isinstance(gruplac.get("institutions"), list) or not str(year).isdigit():
        return {}
    # GrupLAC's existing member enrichment uses all institutions listed for the group.
    listed = institutions(gruplac["institutions"])
    out = {}
    for author in rec.get("authors") or []:
        cod = author.get("id")
        if not cod or not is_group_member(group, year, periods.get(cod, ())):
            continue
        affiliations = author.get("affiliations") or []
        groups = [item for item in affiliations if is_group(item)]
        inferred = [item for item in affiliations if (item.get("gruplac") or {}).get("provenance") == GROUP_INSTITUTIONS]
        selected = []
        for institution in listed:
            hits = [item for item in inferred if match(item, institution)]
            selected.extend(unique([*hits, institution]))
        out[cod] = groups + selected
    return out


def apply_evidence(rec, groups, cv_authors):
    if not groups or not any(groups.values()):
        return rec
    from_cvlac = {}
    for author in cv_authors:
        from_cvlac.setdefault(author.get("id"), []).append(author)
    authors = []
    for author in rec.get("authors") or []:
        cod = author.get("id")
        evidence = {group: values[cod] for group, values in groups.items() if cod in values}
        if evidence:
            originals = from_cvlac.get(cod, [])
            available = [item["affiliations"] for item in originals if isinstance(item.get("affiliations"), list)]
            cv = [item for affiliations in available for item in affiliations] if available else None
            decision = resolve_groups(cv, evidence, missing_affiliations=bool(originals))
            retained = [item for item in author.get("affiliations") or [] if is_group(item)]
            independent = [
                item
                for item in author.get("affiliations") or []
                if (item.get("gruplac") or {}).get("provenance") == THESIS_INSTITUTION
            ]
            if independent:
                decision["thesis_affiliations"] = independent
                if cv is None and all(d["rule"] == "cvlac_retained" for d in decision["decisions"].values()):
                    retained.extend(independent)
            decision["affiliations"] = unique(retained + decision["affiliations"])
            author = {**author, "affiliations": decision["affiliations"], "affiliation_resolution": decision}
        authors.append(author)
    return {**rec, "authors": authors}
