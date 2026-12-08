"""Adapt a saved JJ v95 packet, retaining its original source and record clocks."""
from pathlib import Path

from .contracts import ContractError, json_copy, validate_source_artifact


def adapt_jj_packet(packet, *, verify_packet):
    """Use the existing JJ verifier; do not query or mutate its SQLite database."""
    verify_packet(packet)
    identities = {s["id"]: (f"qq:{s['group_id']}:{s['id']}" if s.get("platform") == "qq"
                            else s["id"]) for s in packet["sources"]}
    sources = []
    for row in packet["sources"]:
        places = row.get("chat_sources") or row.get("locations") or []
        origins = [{**p, **packet["origins"][p["source"]]} for p in places]
        uri = Path(origins[0]["path"]).as_uri() if origins else row.get("url")
        if not uri:
            raise ContractError("JJ source has no original location: " + row["id"])
        chat = row.get("evidence_kind") == "chat"
        acquired = row.get("captured_at") if chat else row.get("observed_at")
        refs = []
        if row.get("parent_source_id"):
            refs.append(identities.get(row["parent_source_id"], row["parent_source_id"]))
        references = []
        reply_rows = row.get("reply") or []
        if isinstance(reply_rows, dict):
            reply_rows = [reply_rows]
        for reply_row in reply_rows:
            reply = reply_row.get("data", reply_row)
            if not reply.get("referencedMessageId"):
                continue
            target = str(reply["referencedMessageId"])
            target_id = identities.get(target)
            if not target_id and row.get("platform") == "qq":
                target_id = f"qq:{row['group_id']}:{target}"
            references.append({"source_id": target_id or target, "native_reply": json_copy(reply)})
        item = dict(id=identities[row["id"]], kind="chat_message" if chat else "research_observation",
            source_uri=uri, locator={"native_id":row["id"], "origins":origins,
                                    "packet_sha256":packet["sha256"]},
            author_id=(row.get("platform", "source") + ":" + row["author_key"]) if row.get("author_key") else None,
            author_name=row.get("display_name") or row.get("speaker"),
            event_at=row.get("time") if chat else row.get("event_time"), published_at=row.get("published_at"),
            acquired_at=acquired, generated_at=None if chat else row.get("observed_at"),
            text=row["text"], source_refs=refs, references=references,
            coverage={"text":"saved_JJ_packet_projection", "original_review":"preserved_from_existing_work",
                      "origin_kind":row.get("origin_kind"), "image":"not_newly_reviewed_by_bridge"},
            legacy_source=json_copy(row))
        sources.append(validate_source_artifact(item))
    experiences = []
    for row in packet["memories"]:
        if row["kind"] != "episode":
            continue
        missing = set(row["source_ids"]) - identities.keys()
        if missing:
            raise ContractError("JJ episode lacks source dependencies: " + ",".join(sorted(missing)))
        experiences.append(dict(id="jj95:"+row["id"], question=row["title"],
            interpretation=row["learning"], source_refs=[identities[x] for x in row["source_ids"]],
            generated_at=row["recorded_at"], mechanism_tags=list(row.get("cues", [])), context_tags=[],
            conditions=[], limits=[*row.get("limits", []), row.get("study", "原经历，非新增独立评价")],
            case_mode="retrospective", event_id=row["id"],
            source_group_ids=sorted({o["sha256"] for v in row.get("source_aliases", {}).values()
                                    for o in v.get("originals", [])}),
            sequence=list(row.get("sequence", [])), legacy_record=json_copy(row)))
    return {"sources":sources, "experiences":experiences,
            "provenance":{"packet_sha256":packet["sha256"],"created_at":packet["created_at"],
                          "as_of":packet["as_of"],"mode":packet["mode"],"new_learning":False}}
