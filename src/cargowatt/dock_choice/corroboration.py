"""Evidence-adjudicated stability of the public primary slot.

A replenishment station keeps one stable *public primary* per physical entity.
Role-restricted (internal) copies are recalled only for authorized requests and
never reach an unauthorized response; internal scheduling nevertheless uses a
verified internal plug port as corroborating evidence for the public primary
when the public row itself is missing the requested connector parameter.

The rule encoded here is the story's adjudication:

* the public key always stays the rendered primary of its entity group -- the
  primary must not change with the caller's roles;
* an internal same-entity copy may witness the public primary's battery verdict
  only when its compatible port is *verified* (a computed operator witness from
  a certified outlet, with no explicit unverified marker);
* the internal copy remains a supporting duplicate (weak support / copy count),
  never the elevated face;
* when the internal copy disappears from an active generation, the next review
  finds no corroborator and the verdict is re-evaluated from current evidence.

The stage is a strict no-op whenever the visible candidate pool contains no
role-restricted sibling, so the unauthorized (public-only) path keeps its exact
scores, gaps and filter counts.
"""

from collections import defaultdict
from dataclasses import replace

from ..energy_reservations.energy_reservations_rules import check as operation_check
from ..energy_reservations.energy_reservations_rules import settings as operation_settings
from .confidence_band import configure
from .contracts import DisplayPolicy


CONNECTOR_FACET = 'connector'
ENERGY_FACET = 'watt_hours'
CORROBORATION_TYPE = 'primary_corroboration'

# Marker names that assert a plug port has been verified by an upstream record.
_POSITIVE_FLAGS = ('verified', 'certified', 'proven', 'confirmed')
_TIMESTAMP_KEYS = ('verified_at', 'last_verified_at', 'verified_observed_at', 'checked_at')
_REGISTRY_KEYS = ('verified_connectors', 'verified_ports')


def identity_of(hit, field):
    identity = hit.row['attributes'].get(field)
    return identity if isinstance(identity, str) and identity else hit.key


def port_witness(candidate):
    """Return the real connector witness produced by the operation check."""
    if candidate is None:
        return None
    for piece in candidate.evidence:
        if piece.get('type') == 'operator_check' and isinstance(piece.get('point_watts'), int) \
                and piece.get('dwell_minutes', 0) > 0:
            return piece
    return None


def _matching_outlets(row, connector):
    outlets = row['attributes'].get('electrical')
    if not isinstance(outlets, list):
        return ()
    matches = []
    for outlet in outlets:
        if not isinstance(outlet, dict):
            continue
        modes = outlet.get('modes')
        if isinstance(modes, list) and connector in modes:
            matches.append(outlet)
    return tuple(matches)


def verify_port(row, connector, at, witness):
    """Adjudicate whether the compatible port behind ``witness`` is verified.

    The operation witness itself is computed from a certified outlet
    (``watts`` validated as certified wattage, schedule blocks and dwell
    limits checked). An explicit ``verified: false`` style marker vetoes the
    port. Positive markers or past verification timestamps only strengthen the
    provenance basis. Returns a descriptor, or ``None`` when the port cannot
    adjudicate the primary replacement.
    """
    if witness is None:
        return None
    outlets = _matching_outlets(row, connector)
    if not outlets:
        return None

    basis = 'OPERATOR_WITNESS'
    verified_at = None

    def note_timestamp(value):
        nonlocal verified_at
        if type(value) is int and 0 <= value <= at:
            verified_at = max(verified_at or 0, value)
            return True
        return False

    for outlet in outlets:
        for flag in _POSITIVE_FLAGS:
            if outlet.get(flag) is False:
                return None
        for flag in _POSITIVE_FLAGS:
            if outlet.get(flag) is True:
                basis = 'VERIFIED_PORT_MARK'
        for key in _TIMESTAMP_KEYS:
            if note_timestamp(outlet.get(key)) and basis == 'OPERATOR_WITNESS':
                basis = 'VERIFIED_PORT_TIMESTAMP'
        proof = outlet.get('verification')
        if isinstance(proof, dict):
            seen = proof.get('observed_at', proof.get('verified_at'))
            if proof.get('verified') is True or note_timestamp(seen):
                basis = 'VERIFIED_PORT_RECORD'

    for key in _REGISTRY_KEYS:
        registry = row['attributes'].get(key)
        entries = registry if isinstance(registry, list) else (
            [registry] if isinstance(registry, dict) else [])
        for entry in entries:
            if isinstance(entry, str):
                if entry == connector:
                    basis = 'VERIFIED_PORT_REGISTRY'
            elif isinstance(entry, dict) and entry.get('connector') == connector:
                if entry.get('verified') is False:
                    return None
                seen = entry.get('observed_at', entry.get('verified_at'))
                if entry.get('verified') is True or note_timestamp(seen):
                    basis = 'VERIFIED_PORT_REGISTRY'

    return {'basis': basis, 'verified_at': verified_at,
            'point_watts': witness.get('point_watts'),
            'dwell_minutes': witness.get('dwell_minutes')}


def _canonical_key(hit):
    return (-hit.score, -hit.row['revision'], hit.key)


def reconcile_primaries(snapshot, request, scored, checked, cohort):
    """Stabilize public primaries with verified internal-port corroboration.

    Returns ``(pool, adjudications)`` where ``pool`` is the candidate list to
    hand to selection (the accepted operation pool with corroborated public
    primaries substituted in) and ``adjudications`` is the additive evidence
    record for the response.
    """
    if not request.facets.get(CONNECTOR_FACET) or ENERGY_FACET not in request.facets:
        return list(checked), []

    rule = configure(DisplayPolicy.load(snapshot.policy))
    field = rule.identity_field
    budget = operation_settings(snapshot.policy.get('operation', {}))

    checked_by_key = {hit.key: hit for hit in checked}
    pool_by_key = dict(checked_by_key)

    groups = defaultdict(list)
    for hit in scored:
        groups[identity_of(hit, field)].append(hit)

    adjudications = []
    for identity, members in groups.items():
        publics = [hit for hit in members if not hit.row.get('roles')]
        internals = [hit for hit in members if hit.row.get('roles')]
        if not publics or not internals:
            continue

        # The stable face of the entity is the best public member under the
        # usual score/revision/key ordering.
        primary = min(publics, key=_canonical_key)

        own_witness = port_witness(checked_by_key.get(primary.key))
        if own_witness is not None:
            # The public primary already proves its own compatible port.
            continue

        corroborator = None
        verification = None
        for inner in sorted(internals, key=_canonical_key):
            inner_checked = checked_by_key.get(inner.key)
            if inner_checked is None:
                continue
            witness = port_witness(inner_checked)
            if witness is None:
                continue
            verdict_proof = verify_port(inner.row, request.facets[CONNECTOR_FACET],
                                        request.at, witness)
            if verdict_proof is None:
                continue
            # Recompute the exact operational verdict from the verified port so
            # the transferred score adjustment and witness are canonical.
            try:
                verdict = operation_check(inner.row, request, budget, cohort)
            except (ValueError, TypeError):
                continue
            if verdict.denial or not isinstance(verdict.details, dict):
                continue
            corroborator = inner_checked
            verification = verdict_proof
            break

        if corroborator is None:
            continue

        witness_details = dict(verdict.details)
        transferred = replace(
            primary,
            signal=primary.signal * verdict.multiplier,
            evidence=(*primary.evidence,
                      {'type': 'operator_check', **witness_details},
                      {'type': CORROBORATION_TYPE, 'identity': identity,
                       'source': corroborator.key,
                       'connector': request.facets[CONNECTOR_FACET],
                       'verified': True, 'basis': verification['basis'],
                       'dwell_minutes': witness_details.get('dwell_minutes'),
                       'point_watts': witness_details.get('point_watts')}),
        )
        pool_by_key[primary.key] = transferred
        adjudications.append({
            'identity': identity,
            'primary': primary.key,
            'group': primary.row['group'],
            'connector': request.facets[CONNECTOR_FACET],
            'verified': True,
            'basis': verification['basis'],
            'corroborated_by': [corroborator.key],
            'witness': witness_details,
            'support_copies': len(internals),
        })

    return list(pool_by_key.values()), adjudications
