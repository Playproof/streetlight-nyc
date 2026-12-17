"""ACID Peer Consensus Engine, Server-Timed Canary Shadow-Throttling & Reputation Progression."""

from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any
from uuid import UUID

import psycopg
from fastapi import HTTPException
from psycopg.types.json import Jsonb

from app.config import get_settings
from app.services.asp_calendar import NYC_TZ
from app.services.r2 import get_r2_service
from app.services.sweep_nyc import get_sweep_nyc_service

TRANSIT_KINDS = ("subway_platform_barrier", "subway_entrance", "elevator_escalator")
ASP_KINDS = ("asp_sign_pole", "asp_blockface")

TIER_WEIGHTS = {
    1: Decimal("0.75"),
    2: Decimal("1.00"),
    3: Decimal("1.50"),
}
THROTTLED_WEIGHT = Decimal("0.10")
QUORUM_VERIFY_WEIGHT = Decimal("2.50")
QUORUM_REJECT_WEIGHT = Decimal("2.00")
QUORUM_DISPUTE_SPLIT = Decimal("1.50")
MAX_PAIR_VOTES_7D = 3
MIN_CANARIES_FOR_TIER2 = 2


def _tier_base_weight(trust_tier: int) -> Decimal:
    return TIER_WEIGHTS.get(int(trust_tier), Decimal("0.75"))


def select_next_review_card(
    conn: psycopg.Connection,
    voter_id: UUID,
    force_canary: bool | None = None,
    module: str | None = None,
) -> dict[str, Any] | None:
    """Return the next eligible peer-review submission (injecting ~10% opaque gold-standard canaries)."""
    card: dict[str, Any] | None = None
    kind_filter = (
        list(TRANSIT_KINDS)
        if module == "transit"
        else list(ASP_KINDS)
        if module == "asp"
        else None
    )
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT COUNT(*) AS total_votes,
                   COUNT(*) FILTER (WHERE is_canary = true) AS canary_votes
            FROM verification_votes
            WHERE voter_id = %(vid)s
            """,
            {"vid": voter_id},
        )
        counts = cur.fetchone()
        total_votes = int(counts["total_votes"])
        canary_votes = int(counts["canary_votes"])

        # Randomized 10% canary draw, plus guaranteed early canary by slot 2 if voter hasn't seen one yet
        should_try_canary = (
            force_canary
            if force_canary is not None
            else (
                (total_votes >= 2 and canary_votes == 0)
                or ((total_votes % 10) == 4)
                or (secrets.randbelow(10) == 0)
            )
        )

        kind_clause = "AND a.kind::text = ANY(%(kinds)s)" if kind_filter else ""

        if should_try_canary:
            canary_params: dict[str, Any] = {"vid": voter_id}
            if kind_filter:
                canary_params["kinds"] = kind_filter
            cur.execute(
                f"""
                SELECT s.submission_id, s.asset_id, s.r2_object_key, s.r2_anchor_key,
                       s.claimed_state, s.captured_at, s.is_canary,
                       a.kind::text AS asset_kind, a.external_key, a.structure_type,
                       a.borough, a.cscl_physical_id, a.official_meta
                FROM submissions s
                JOIN canonical_assets a ON a.asset_id = s.asset_id
                WHERE s.is_canary = true
                  AND s.pii_redacted = false
                  AND s.user_id != %(vid)s
                  {kind_clause}
                  AND NOT EXISTS (
                    SELECT 1 FROM verification_votes v
                    WHERE v.submission_id = s.submission_id AND v.voter_id = %(vid)s
                  )
                ORDER BY random()
                LIMIT 1
                """,
                canary_params,
            )
            card = cur.fetchone()

        if card is None:
            # Fetch oldest eligible pending_peer_review item excluding self and >=3 pair votes in 7d
            params: dict[str, Any] = {"vid": voter_id, "max_pair": MAX_PAIR_VOTES_7D}
            if kind_filter:
                params["kinds"] = kind_filter
            cur.execute(
                f"""
                SELECT s.submission_id, s.asset_id, s.r2_object_key, s.r2_anchor_key,
                       s.claimed_state, s.captured_at, s.is_canary,
                       a.kind::text AS asset_kind, a.external_key, a.structure_type,
                       a.borough, a.cscl_physical_id, a.official_meta
                FROM submissions s
                JOIN canonical_assets a ON a.asset_id = s.asset_id
                WHERE s.status = 'pending_peer_review'
                  AND s.is_canary = false
                  AND s.pii_redacted = false
                  AND s.user_id != %(vid)s
                  {kind_clause}
                  AND NOT EXISTS (
                    SELECT 1 FROM verification_votes v
                    WHERE v.submission_id = s.submission_id AND v.voter_id = %(vid)s
                  )
                  AND (
                    SELECT COUNT(*)
                    FROM verification_votes v2
                    JOIN submissions s2 ON s2.submission_id = v2.submission_id
                    WHERE v2.voter_id = %(vid)s
                      AND s2.user_id = s.user_id
                      AND s2.is_canary = false
                      AND v2.created_at > now() - interval '7 days'
                  ) < %(max_pair)s
                ORDER BY s.uploaded_at ASC
                LIMIT 1
                """,
                params,
            )
            card = cur.fetchone()

        if card is not None:
            # Record server-side timestamp using PostgreSQL clock_timestamp() to defeat client response_ms spoofing
            cur.execute(
                """
                INSERT INTO review_assignments (voter_id, submission_id, served_at)
                VALUES (%(vid)s, %(sid)s, clock_timestamp())
                ON CONFLICT (voter_id, submission_id) DO UPDATE
                  SET served_at = CASE
                    WHEN review_assignments.served_at < clock_timestamp() - interval '15 minutes' THEN clock_timestamp()
                    ELSE review_assignments.served_at
                  END
                """,
                {"vid": voter_id, "sid": card["submission_id"]},
            )
    conn.commit()
    return card


def record_vote_and_resolve(
    conn: psycopg.Connection,
    submission_id: UUID,
    voter_id: UUID,
    verdict: str,
    response_ms: int,
) -> dict[str, Any]:
    """Record a peer-review vote and evaluate consensus inside a deadlock-free row-locked ACID transaction."""
    settings = get_settings()
    now = datetime.now(timezone.utc)

    r2_keys_to_purge: list[str] = []

    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT submission_id, asset_id, user_id, claimed_state, status::text AS status,
                   is_canary, canary_expected_verdict::text AS canary_expected_verdict,
                   escrow_points, captured_at, r2_object_key, r2_anchor_key
            FROM submissions
            WHERE submission_id = %(sid)s
            FOR UPDATE
            """,
            {"sid": submission_id},
        )
        sub = cur.fetchone()
        if sub is None:
            raise HTTPException(status_code=404, detail="Submission not found")

        if str(sub["user_id"]) == str(voter_id):
            raise HTTPException(status_code=403, detail="Self-review is forbidden")

        # Lock BOTH voter and submitter in deterministic UUID sort order to prevent AB-BA deadlocks
        # and serialize concurrent votes by the same voter across distinct submissions.
        cur.execute(
            """
            SELECT user_id, trust_tier, vote_weight, canary_correct, canary_total,
                   points_balance, points_pending, accepted_captures, rejected_captures,
                   shadowbanned
            FROM users
            WHERE user_id IN (%(u1)s, %(u2)s)
            ORDER BY user_id ASC
            FOR UPDATE
            """,
            {"u1": voter_id, "u2": sub["user_id"]},
        )
        locked_users = {str(r["user_id"]): r for r in cur.fetchall()}
        voter = locked_users.get(str(voter_id))
        submitter = locked_users.get(str(sub["user_id"]))
        if voter is None:
            raise HTTPException(status_code=401, detail="Voter account not found")
        if submitter is None:
            raise HTTPException(status_code=404, detail="Submitter account not found")

        cur.execute(
            "SELECT 1 FROM verification_votes WHERE submission_id = %(sid)s AND voter_id = %(vid)s",
            {"sid": submission_id, "vid": voter_id},
        )
        if cur.fetchone() is not None:
            raise HTTPException(status_code=409, detail="Already voted on this submission")

        # Enforce server-side queue assignment (closes direct vote bypass of random routing, canaries & timing)
        cur.execute(
            """
            SELECT GREATEST(
              0,
              FLOOR(EXTRACT(EPOCH FROM (clock_timestamp() - served_at)) * 1000)
            )::int AS server_ms
            FROM review_assignments
            WHERE voter_id = %(vid)s AND submission_id = %(sid)s
            FOR UPDATE
            """,
            {"vid": voter_id, "sid": submission_id},
        )
        assign_row = cur.fetchone()
        if assign_row is None or assign_row["server_ms"] is None:
            raise HTTPException(
                status_code=403,
                detail="Submission was not assigned to this reviewer via /review/next",
            )
        effective_ms = min(int(response_ms), int(assign_row["server_ms"]))
        cur.execute(
            "DELETE FROM review_assignments WHERE voter_id = %(vid)s AND submission_id = %(sid)s",
            {"vid": voter_id, "sid": submission_id},
        )

        if not sub["is_canary"]:
            if sub["status"] != "pending_peer_review":
                raise HTTPException(
                    status_code=409,
                    detail=f"Submission is already resolved ({sub['status']})",
                )
            # Enforce strict max-3 pair votes in 7 days across all verdicts (blocks both collusion & targeted griefing)
            cur.execute(
                """
                SELECT COUNT(*) AS pair_votes
                FROM verification_votes v
                JOIN submissions s ON s.submission_id = v.submission_id
                WHERE v.voter_id = %(vid)s
                  AND s.user_id = %(author_id)s
                  AND s.is_canary = false
                  AND v.created_at > now() - interval '7 days'
                """,
                {"vid": voter_id, "author_id": sub["user_id"]},
            )
            if int(cur.fetchone()["pair_votes"]) >= MAX_PAIR_VOTES_7D:
                raise HTTPException(
                    status_code=403,
                    detail="Pair-review affinity limit exceeded for this submitter",
                )

        canary_correct = int(voter["canary_correct"])
        canary_total = int(voter["canary_total"])
        shadowbanned = bool(voter["shadowbanned"])
        new_vote_weight = Decimal(str(voter["vote_weight"]))

        # Fast-tap bot detection (< 600 ms)
        if effective_ms < 600:
            shadowbanned = True
            new_vote_weight = THROTTLED_WEIGHT

        # Canary grading (returns opaque 'pending_peer_review' status so client cannot detect canaries)
        if sub["is_canary"]:
            expected = sub["canary_expected_verdict"]
            is_correct = (verdict == expected) or (
                expected is not None
                and expected.startswith("reject_")
                and verdict.startswith("reject_")
            )
            canary_total += 1
            if is_correct:
                canary_correct += 1
            rolling_accuracy = canary_correct / float(canary_total)
            if rolling_accuracy < 0.80 or shadowbanned:
                new_vote_weight = THROTTLED_WEIGHT
            else:
                new_vote_weight = _tier_base_weight(int(voter["trust_tier"]))

            weight_applied = new_vote_weight
            voter_points = int(voter["points_balance"]) + (
                settings.review_vote_points if (is_correct and weight_applied > THROTTLED_WEIGHT) else 0
            )

            cur.execute(
                """
                UPDATE users
                SET canary_correct = %(cc)s,
                    canary_total = %(ct)s,
                    vote_weight = %(vw)s,
                    shadowbanned = %(sb)s,
                    points_balance = %(pts)s,
                    updated_at = now()
                WHERE user_id = %(vid)s
                """,
                {
                    "cc": canary_correct,
                    "ct": canary_total,
                    "vw": new_vote_weight,
                    "sb": shadowbanned,
                    "pts": voter_points,
                    "vid": voter_id,
                },
            )
            cur.execute(
                """
                INSERT INTO verification_votes (
                  submission_id, voter_id, verdict, weight_applied, is_canary, response_ms
                )
                VALUES (%(sid)s, %(vid)s, %(verdict)s::vote_verdict, %(w)s, true, %(ms)s)
                RETURNING vote_id
                """,
                {
                    "sid": submission_id,
                    "vid": voter_id,
                    "verdict": verdict,
                    "w": weight_applied,
                    "ms": effective_ms,
                },
            )
            vote_id = cur.fetchone()["vote_id"]
            conn.commit()
            return {
                "vote_id": vote_id,
                "submission_id": submission_id,
                "submission_status": "pending_peer_review",
                "weight_applied": float(weight_applied),
                "voter_points_balance": voter_points,
                "voter_vote_weight": float(new_vote_weight),
                "is_delta_change": False,
            }

        # Standard peer-review vote
        if canary_total > 0 and (canary_correct / float(canary_total)) < 0.80:
            new_vote_weight = THROTTLED_WEIGHT
        if shadowbanned:
            new_vote_weight = THROTTLED_WEIGHT

        weight_applied = new_vote_weight
        voter_points = int(voter["points_balance"]) + (
            settings.review_vote_points if weight_applied > THROTTLED_WEIGHT else 0
        )

        cur.execute(
            """
            UPDATE users
            SET vote_weight = %(vw)s,
                shadowbanned = %(sb)s,
                points_balance = %(pts)s,
                updated_at = now()
            WHERE user_id = %(vid)s
            """,
            {
                "vw": new_vote_weight,
                "sb": shadowbanned,
                "pts": voter_points,
                "vid": voter_id,
            },
        )

        cur.execute(
            """
            INSERT INTO verification_votes (
              submission_id, voter_id, verdict, weight_applied, is_canary, response_ms
            )
            VALUES (%(sid)s, %(vid)s, %(verdict)s::vote_verdict, %(w)s, false, %(ms)s)
            RETURNING vote_id
            """,
            {
                "sid": submission_id,
                "vid": voter_id,
                "verdict": verdict,
                "w": weight_applied,
                "ms": effective_ms,
            },
        )
        vote_id = cur.fetchone()["vote_id"]

        # Aggregate votes; shadow-throttled (0.10) bots cannot unilaterally trigger flag_pii holds
        cur.execute(
            """
            SELECT
              COALESCE(SUM(weight_applied) FILTER (WHERE verdict = 'confirm'), 0) AS confirm_w,
              COUNT(DISTINCT voter_id) FILTER (WHERE verdict = 'confirm') AS confirm_n,
              COALESCE(SUM(weight_applied) FILTER (WHERE verdict::text LIKE 'reject_%%'), 0) AS reject_w,
              COALESCE(SUM(weight_applied) FILTER (WHERE verdict = 'flag_pii'), 0) AS pii_w
            FROM verification_votes
            WHERE submission_id = %(sid)s
            """,
            {"sid": submission_id},
        )
        agg = cur.fetchone()
        confirm_w = Decimal(str(agg["confirm_w"]))
        confirm_n = int(agg["confirm_n"])
        reject_w = Decimal(str(agg["reject_w"]))
        has_trusted_pii_flag = Decimal(str(agg["pii_w"])) >= Decimal("0.75")

        # Require proven field history (accepted_captures >= 1 AND points_balance > 0) before dropping from 3 to 2 voters
        is_unproven_submitter = (
            int(submitter["accepted_captures"]) == 0 or int(submitter["points_balance"]) == 0
        )
        min_confirm_voters = 3 if is_unproven_submitter else 2

        new_status = "pending_peer_review"
        is_delta_change = False
        escrow_pts = int(sub["escrow_points"] or settings.base_capture_points)

        if has_trusted_pii_flag:
            new_status = "disputed"
            sanitized_claim = dict(sub["claimed_state"] or {})
            sanitized_claim.pop("observed_schedule_note", None)
            cur.execute(
                """
                UPDATE submissions
                SET status = 'disputed',
                    pii_redacted = true,
                    claimed_state = %(claim)s,
                    resolved_at = now()
                WHERE submission_id = %(sid)s
                """,
                {"sid": submission_id, "claim": Jsonb(sanitized_claim)},
            )
            cur.execute(
                """
                UPDATE users
                SET points_pending = GREATEST(0, points_pending - %(escrow)s), updated_at = now()
                WHERE user_id = %(uid)s
                """,
                {"escrow": escrow_pts, "uid": sub["user_id"]},
            )
            if sub.get("r2_object_key"):
                r2_keys_to_purge.append(str(sub["r2_object_key"]))
            if sub.get("r2_anchor_key"):
                r2_keys_to_purge.append(str(sub["r2_anchor_key"]))
        elif confirm_w >= QUORUM_DISPUTE_SPLIT and reject_w >= QUORUM_DISPUTE_SPLIT:
            new_status = "disputed"
            cur.execute(
                """
                UPDATE submissions
                SET status = 'disputed', resolved_at = now()
                WHERE submission_id = %(sid)s
                """,
                {"sid": submission_id},
            )
            cur.execute(
                """
                UPDATE users
                SET points_pending = GREATEST(0, points_pending - %(escrow)s), updated_at = now()
                WHERE user_id = %(uid)s
                """,
                {"escrow": escrow_pts, "uid": sub["user_id"]},
            )
        elif confirm_w >= QUORUM_VERIFY_WEIGHT and confirm_n >= min_confirm_voters:
            new_status = "verified"
            cur.execute(
                """
                SELECT kind::text AS kind, cscl_physical_id, official_meta, verified_state
                FROM canonical_assets
                WHERE asset_id = %(aid)s
                FOR UPDATE
                """,
                {"aid": sub["asset_id"]},
            )
            asset_row = cur.fetchone()
            prev_state = asset_row["verified_state"] or {}
            claimed_state = sub["claimed_state"] or {}
            asset_kind = asset_row["kind"]

            if asset_kind == "asp_sign_pole":
                # Only actual discrepancy_type transitions qualify for 2x delta bounty (no 1-char note farming)
                is_delta_change = claimed_state.get("discrepancy_type") != prev_state.get("discrepancy_type")
            elif asset_kind == "asp_blockface":
                if claimed_state.get("mode") == "broom_sighting":
                    # Live sightings earn normal points and never steal the 6h delta cooldown from curb audits
                    is_delta_change = False
                else:
                    sub_nyc_date = sub["captured_at"].astimezone(NYC_TZ).date()
                    verdict_changed = claimed_state.get("curb_verdict") != prev_state.get("curb_verdict")
                    dsny_contradiction = (
                        claimed_state.get("curb_verdict") in ("center_lane_bypass", "ghost_no_show")
                        and get_sweep_nyc_service().was_swept_on_nyc_date(
                            asset_row["cscl_physical_id"], sub_nyc_date
                        )
                    )
                    is_delta_change = verdict_changed or dsny_contradiction
            else:
                is_delta_change = claimed_state != prev_state

            on_cooldown = False
            if is_delta_change and settings.delta_cooldown_hours > 0:
                cutoff = now - timedelta(hours=settings.delta_cooldown_hours)
                cur.execute(
                    """
                    SELECT 1 FROM asset_state_history
                    WHERE asset_id = %(aid)s
                      AND is_delta_change = true
                      AND promoted_at > %(cutoff)s
                    LIMIT 1
                    """,
                    {"aid": sub["asset_id"], "cutoff": cutoff},
                )
                on_cooldown = cur.fetchone() is not None

            # Additional per-NYC-day cap on asp_blockface 2x audit bounties
            if is_delta_change and not on_cooldown and asset_kind == "asp_blockface":
                nyc_day_start = (
                    now.astimezone(NYC_TZ).replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
                )
                cur.execute(
                    """
                    SELECT 1 FROM asset_state_history
                    WHERE asset_id = %(aid)s
                      AND is_delta_change = true
                      AND promoted_at >= %(day_start)s
                    LIMIT 1
                    """,
                    {"aid": sub["asset_id"], "day_start": nyc_day_start},
                )
                on_cooldown = cur.fetchone() is not None

            payout = escrow_pts * 2 if (is_delta_change and not on_cooldown) else escrow_pts

            cur.execute(
                """
                UPDATE canonical_assets
                SET verified_state = %(new_state)s,
                    last_verified_at = now(),
                    updated_at = now()
                WHERE asset_id = %(aid)s
                """,
                {"new_state": Jsonb(claimed_state), "aid": sub["asset_id"]},
            )
            cur.execute(
                """
                INSERT INTO asset_state_history (
                  asset_id, winning_submission, previous_state, new_state,
                  is_delta_change, official_meta_snapshot
                )
                VALUES (%(aid)s, %(sid)s, %(prev)s, %(new)s, %(delta)s, %(meta_snap)s)
                """,
                {
                    "aid": sub["asset_id"],
                    "sid": submission_id,
                    "prev": Jsonb(prev_state),
                    "new": Jsonb(claimed_state),
                    "delta": is_delta_change,
                    "meta_snap": Jsonb(asset_row["official_meta"] or {}),
                },
            )
            cur.execute(
                """
                UPDATE submissions
                SET status = 'verified', resolved_at = now()
                WHERE submission_id = %(sid)s
                """,
                {"sid": submission_id},
            )

            new_accepted = int(submitter["accepted_captures"]) + 1
            rejected_n = int(submitter["rejected_captures"])
            new_pending = max(0, int(submitter["points_pending"]) - escrow_pts)
            new_balance = int(submitter["points_balance"]) + payout
            sub_tier = int(submitter["trust_tier"])
            sub_weight = Decimal(str(submitter["vote_weight"]))

            # Auto-promote Tier 1 -> Tier 2 ONLY when voter has passed >=2 real canaries at >=80% accuracy
            sub_ct = int(submitter["canary_total"])
            sub_cc = int(submitter["canary_correct"])
            canary_ok = (sub_ct >= MIN_CANARIES_FOR_TIER2) and ((sub_cc / float(sub_ct)) >= 0.80)
            rejection_rate = rejected_n / float(new_accepted + rejected_n)
            if (
                sub_tier == 1
                and not bool(submitter["shadowbanned"])
                and new_accepted >= 5
                and rejection_rate < 0.20
                and canary_ok
            ):
                sub_tier = 2
                sub_weight = TIER_WEIGHTS[2]

            cur.execute(
                """
                UPDATE users
                SET points_pending = %(pend)s,
                    points_balance = %(bal)s,
                    accepted_captures = %(acc)s,
                    trust_tier = %(tier)s,
                    vote_weight = %(vw)s,
                    updated_at = now()
                WHERE user_id = %(uid)s
                """,
                {
                    "pend": new_pending,
                    "bal": new_balance,
                    "acc": new_accepted,
                    "tier": sub_tier,
                    "vw": sub_weight,
                    "uid": sub["user_id"],
                },
            )

        elif reject_w >= QUORUM_REJECT_WEIGHT:
            new_status = "rejected"
            cur.execute(
                """
                UPDATE submissions
                SET status = 'rejected', resolved_at = now()
                WHERE submission_id = %(sid)s
                """,
                {"sid": submission_id},
            )
            cur.execute(
                """
                UPDATE users
                SET points_pending = GREATEST(0, points_pending - %(escrow)s),
                    rejected_captures = rejected_captures + 1,
                    updated_at = now()
                WHERE user_id = %(uid)s
                """,
                {"escrow": escrow_pts, "uid": sub["user_id"]},
            )

        conn.commit()
    if r2_keys_to_purge:
        r2 = get_r2_service()
        for key in r2_keys_to_purge:
            r2.delete_object_quietly(key)
    return {
        "vote_id": vote_id,
        "submission_id": submission_id,
        "submission_status": new_status,
        "weight_applied": float(weight_applied),
        "voter_points_balance": voter_points,
        "voter_vote_weight": float(new_vote_weight),
        "is_delta_change": is_delta_change,
    }
