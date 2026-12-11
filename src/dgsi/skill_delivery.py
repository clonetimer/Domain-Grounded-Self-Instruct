"""Portable operator entry: preparation and replay, with separate GPT advisory review.

No model calls, human attestation, source-rights decision or training admission.
"""
from __future__ import annotations

from collections import defaultdict
from copy import deepcopy
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator
from .l1_blind_review_manifest import build_l1_blind_review_manifest
from .l1_model_projection_preview import SYSTEM_CONTENT
from .schema_validation import diagnostic_report_schema
from .sota_construction_scorecard import DIMENSIONS, CRITICAL


class DeliveryError(ValueError):
    """Fixed operator-facing codes, never raw input material."""


def digest(value: Any) -> str:
    return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                             separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def candidate_digest(row: dict) -> str:
    """Bind the effective instruction, answer and coordinator method attribution.

    Reviewers receive this opaque digest; the arm name stays blinded until review
    finishes. An old review cannot follow an edited instruction or reassigned arm.
    """
    return digest({key: row[key] for key in (
        'trial_id', 'arm', 'comparison_unit_id', 'shared_input_sha256',
        'instruction', 'formal_target')})


def load_json(path: Path) -> Any:
    return parse_json(path.read_text(encoding='utf-8-sig'))


def parse_json(text: str) -> Any:
    """Parse one document or JSONL record using the same strict rules."""
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise DeliveryError('DUPLICATE_JSON_KEY')
            result[key] = value
        return result
    def invalid(_):
        raise DeliveryError('NONFINITE_JSON')
    try:
        value = json.loads(text, object_pairs_hook=unique, parse_constant=invalid)
        digest(value)  # Also reject overflow such as 1e999.
    except DeliveryError:
        raise
    except (ValueError, RecursionError):
        raise DeliveryError('INVALID_JSON') from None
    return value


def _time(value):
    result = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if result.utcoffset() is None:
        raise ValueError('timezone required')
    return result


def project_user(packet: dict, index: int) -> tuple[dict, list[dict]]:
    """Conservative generation projection; never mutate the frozen packet.

    Current-event literature conclusions are quarantined in preparation. History
    needs a declared, traceable time attestation, not an invented publication time.
    The declared attestation is not independently authenticated by this tool.
    """
    case = packet['case']
    inp = deepcopy(case['input'])
    inp['knowledge_evidence'] = []
    original = {h['case_ref']: h for h in inp.get('historical_cases', [])}
    inp['historical_cases'] = []
    blocked = []
    for hit in packet['history_context']['items']:
        meta = hit.get('hit_metadata', {})
        attestation = meta.get('time_provenance', {})
        reason = 'MISSING_TRUSTED_TIME'
        time_refs = ('available_at_source_ref', 'verified_at_source_ref')
        traceable = (isinstance(attestation, dict)
                     and attestation.get('status') == 'TRUSTED_SOURCE_TIME'
                     and all(isinstance(attestation.get(k), str) and attestation[k].strip()
                             for k in time_refs))
        if traceable:
            try:
                cutoff = _time(inp['analysis_cutoff'])
                admissible = (_time(meta['available_at']) <= cutoff
                              and _time(meta['verified_at']) <= cutoff)
                reason = 'AFTER_ANALYSIS_CUTOFF'
            except (KeyError, TypeError, AttributeError, ValueError):
                admissible = False
                reason = 'INVALID_TIME'
        else:
            admissible = False
        if admissible and hit['case_ref'] in original:
            item = deepcopy(original[hit['case_ref']])
            item.update({k: deepcopy(hit[k]) for k in (
                'source_refs', 'event_family_id', 'historical_equipment_scope',
                'hardware_compatibility', 'outcome_status')})
            item['available_at'] = meta['available_at']
            item['verified_at'] = meta['verified_at']
            # L1 hit_metadata is open-ended and may include coordinator notes.
            item['time_provenance'] = {k: attestation[k] for k in ('status', *time_refs)}
            inp['historical_cases'].append(item)
        else:
            blocked.append({'source_case_ref': hit['case_ref'],
                            'reason': reason, 'summary_withheld': True})
    inp['history_retrieval'] = {
        'status': 'HIT' if inp['historical_cases'] else ('BLOCKED' if blocked else 'NO_HIT'),
        'eligible_hits': len(inp['historical_cases']),
        # A source ID can itself disclose the prior event or its outcome.
        'blocked_hits': [{'reason': h['reason'], 'summary_withheld': True} for h in blocked],
    }
    return {
        'data_classification': 'LITERATURE_DERIVED_SYNTHETIC_NOT_REAL_RECORD',
        'case_id': f'SYNTHETIC-EVAL-CASE-{index:03d}',
        'task_type': case['task_type'], 'instruction': case['instruction'], 'input': inp,
    }, blocked


def save_delivery(directory: Path, files: dict[str, Any]) -> None:
    """Write a validated set of local deliverables without reusing an existing directory."""
    directory.mkdir(parents=True, exist_ok=False)
    for name, value in files.items():
        path = directory / name
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open('x', encoding='utf-8', newline='\n') as stream:
            if name.endswith('.md'):
                stream.write(value)
            elif name.endswith('.jsonl'):
                for row in value:
                    stream.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + '\n')
            else:
                stream.write(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + '\n')


def generation_inputs(collection_path: Path, facts_path: Path,
                      recipe_id: str = 'baseline') -> dict:
    """Rebuild generation requests from source for both preparation and intake."""
    return prepare_batch(load_json(collection_path), load_json(facts_path)['cards'], recipe_id)


def prepare_batch(collection: dict, cards: list[dict], recipe_id: str) -> dict:
    """Project one validated in-memory snapshot shared by all build outputs."""
    from .instruction_design import authoring_recipe, RECIPES
    if recipe_id not in RECIPES:
        raise DeliveryError('INSTRUCTION_RECIPE_UNKNOWN')
    recipe = authoring_recipe(recipe_id) if recipe_id != 'baseline' else None
    manifest = build_l1_blind_review_manifest(collection, source_fact_cards=cards)
    by_task = {r['task_id']: r for r in manifest['review_packets']}
    requests, bindings, blocked = [], [], []
    for index, packet in enumerate(collection['packets'], 1):
        user, rejected = project_user(packet, index)
        blocked.extend(rejected)
        requests.append({'request_id': user['case_id'], 'shared_input_sha256': digest(user),
                         'messages': [{'role': 'system', 'content': SYSTEM_CONTENT},
                                      {'role': 'user', 'content': json.dumps(user, ensure_ascii=False)}]})
        bindings.append({'request_id': user['case_id'], 'task_id': packet['task_id'],
                         'packet_sha256': by_task[packet['task_id']]['packet_sha256'],
                         'source_public_sha256': by_task[packet['task_id']]['source_public_sha256'],
                         'shared_input_sha256': requests[-1]['shared_input_sha256'],
                         'blocked_history': rejected, 'not_for_sft': True,
                         'projection_changes': ['current-event literature conclusions quarantined',
                                                'opaque case ID', 'untrusted history content withheld']})
    report = {'decision': 'GENERATION_INPUTS_PREPARED', 'request_count': len(requests),
              'blocked_history_items': len(blocked), 'generation_performed': False,
              'human_expert_review_count': 0, 'admitted_sft_records': 0,
              'gold_eligible': False, 'training_authorized': False,
              'scope': 'LITERATURE_DERIVED_SYNTHETIC; host AI performs authoring and review'}
    files = {'generation_requests.jsonl': requests,
                  'coordinator/bindings.json': {'not_for_sft': True, 'bindings': bindings},
                  'coordinator/human_review_manifest.json': manifest, 'status.json': report}
    if recipe is not None:
        files['authoring_recipe.json'] = recipe
        report['authoring_recipe_id'] = recipe_id
    properties = {
        'request_id': {'type': 'string'},
        'shared_input_sha256': {'type': 'string', 'pattern': '^[0-9a-f]{64}$'},
        'formal_target': diagnostic_report_schema(),
    }
    if recipe_id != 'baseline':
        properties['method_record'] = {
            'type': 'object', 'description': 'See authoring_recipe.json record_contract'}
    files['response.schema.json'] = {
        '$schema': 'https://json-schema.org/draft/2020-12/schema',
        'type': 'object', 'additionalProperties': False,
        'required': list(properties), 'properties': properties,
    }
    return files


def prepare(collection_path: Path, facts_path: Path, output: Path,
            recipe_id: str = 'baseline') -> dict:
    files = generation_inputs(collection_path, facts_path, recipe_id)
    save_delivery(output, files)
    return files['status.json']


def summarize_ai_reviews(trials: list[dict], reviews: list[dict]) -> dict:
    indexed = defaultdict(list)
    ids = {row['trial_id'] for row in trials}
    if len(ids) != len(trials):
        raise DeliveryError('DUPLICATE_TRIAL')
    for review in reviews:
        if review.get('trial_id') not in ids:
            raise DeliveryError('UNKNOWN_REVIEW_TRIAL')
        indexed[review['trial_id']].append(review)
    decisions, arms = [], defaultdict(list)
    for row in trials:
        pair = indexed[row['trial_id']]
        if len(pair) != 2:
            raise DeliveryError('TWO_GPT_REVIEWS_REQUIRED')
        tokens = [r.get('reviewer_token') for r in pair]
        if (any(not isinstance(t, str) or not t.strip() for t in tokens)
                or len({t.strip() for t in tokens}) != 2):
            raise DeliveryError('GPT_REVIEWERS_MUST_DIFFER')
        for r in pair:
            if r.get('reviewer_kind') != 'GPT':
                raise DeliveryError('GPT_REVIEW_MUST_BE_LABELED')
            if (r.get('shared_input_sha256') != row['shared_input_sha256']
                    or r.get('target_sha256') != digest(row['formal_target'])
                    or r.get('candidate_sha256') != candidate_digest(row)):
                raise DeliveryError('STALE_GPT_REVIEW')
            scores = r.get('scores', {})
            if (not isinstance(scores, dict) or set(scores) != set(DIMENSIONS)
                    or any(type(v) is not int or v not in (0, 1, 2) for v in scores.values())):
                raise DeliveryError('GPT_REVIEW_SCORES_INVALID')
            if (r.get('recommendation') not in ('ACCEPT', 'REVISE', 'REJECT')
                    or not isinstance(r.get('critical_failures'), list)
                    or any(c not in CRITICAL for c in r['critical_failures'])):
                raise DeliveryError('GPT_REVIEW_DECISION_INVALID')
        scores = {d: sum(r['scores'][d] for r in pair) / 2 for d in DIMENSIONS}
        critical = sorted({c for r in pair for c in r['critical_failures']})
        accept = (not critical and all(r['recommendation'] == 'ACCEPT' for r in pair)
                  and all(v > 0 for r in pair for v in r['scores'].values()))
        disagree = (pair[0]['scores'] != pair[1]['scores']
                    or pair[0]['recommendation'] != pair[1]['recommendation']
                    or set(pair[0]['critical_failures']) != set(pair[1]['critical_failures']))
        result = {'trial_id': row['trial_id'], 'arm': row['arm'],
                  'comparison_unit_id': row['comparison_unit_id'],
                  'gpt_mean_dimension_scores': scores, 'gpt_score_out_of_20': sum(scores.values()),
                  'critical_failures': critical, 'reviewer_disagreement': disagree,
                  'decision': 'AI_CONSENSUS_ACCEPT_DEV_ONLY' if accept else 'AI_REVIEW_REQUIRES_REVISION'}
        decisions.append(result)
        arms[row['arm']].append(result)
    return {'schema_version': 'dgsi-gpt-advisory-summary.v1',
            'review_kind': 'GPT_ADVISORY_NOT_HUMAN_EXPERT',
            'gpt_reviewed_candidates': len(trials), 'gpt_review_records': len(reviews),
            'human_expert_review_count': 0,
            'ai_consensus_accept_count': sum(r['decision'] == 'AI_CONSENSUS_ACCEPT_DEV_ONLY' for r in decisions),
            'disagreement_count': sum(r['reviewer_disagreement'] for r in decisions),
            'trials': decisions,
            'arms': {arm: {'candidates': len(rows),
                           'gpt_mean_score_out_of_20': sum(r['gpt_score_out_of_20'] for r in rows) / len(rows),
                           'critical_failure_candidates': sum(bool(r['critical_failures']) for r in rows),
                           'ai_consensus_accept_count': sum(r['decision'] == 'AI_CONSENSUS_ACCEPT_DEV_ONLY' for r in rows)}
                     for arm, rows in sorted(arms.items())},
            'gold_eligible': False, 'training_authorized': False,
            'admitted_sft_records': 0, 'official_splits_assigned': False,
            'downstream_sft_result': 'NOT_RUN'}


def _validate_replay_generations(bundle, listed, trials, cases):
    """Bind reviewed rows back to raw generations and optional authoring records."""
    from .instruction_design import resolve_instruction_design
    cache = {}
    for row in trials:
        relative = row.get('generation_file')
        prompt_path = f"prompts/{row['arm']}.json"
        if (relative not in listed or prompt_path not in listed
                or 'method_record' in row):
            raise DeliveryError('REPLAY_GENERATION_BINDING_INVALID')
        if relative not in cache:
            raw = load_json(bundle / relative)
            by_unit = {c['comparison_unit_id']: c for c in raw['candidates']}
            if len(by_unit) != len(raw['candidates']) or set(by_unit) != set(cases):
                raise DeliveryError('REPLAY_GENERATION_BINDING_INVALID')
            cache[relative] = (raw['arm'], by_unit,
                               sha256((bundle / relative).read_bytes()).hexdigest())
        raw_arm, by_unit, checksum = cache[relative]
        candidate = by_unit[row['comparison_unit_id']]
        if (raw_arm != row['arm'] or checksum != row.get('generation_file_sha256')
                or any(candidate.get(k) != row[k] for k in (
                    'comparison_unit_id', 'shared_input_sha256', 'instruction', 'formal_target'))):
            raise DeliveryError('REPLAY_GENERATION_BINDING_INVALID')
        expected = load_json(bundle / prompt_path).get('authoring_recipe')
        record = candidate.get('method_record')
        has_recipe = isinstance(record, dict) and 'recipe_id' in record
        if expected is not None or has_recipe:
            if expected is not None and (
                    not isinstance(record, dict)
                    or record.get('recipe_id') != expected['recipe_id']
                    or record.get('recipe_version') != expected['recipe_version']):
                raise DeliveryError('REPLAY_INSTRUCTION_RECIPE_MISMATCH')
            selected = resolve_instruction_design(cases[row['comparison_unit_id']]['user'], record)
            if selected != row['instruction']:
                raise DeliveryError('REPLAY_SELECTED_INSTRUCTION_MISMATCH')


def replay(bundle: Path, output: Path) -> dict:
    manifest = load_json(bundle / 'replay_manifest.json')
    listed = set()
    for entry in manifest['files']:
        relative = Path(entry['path'])
        if relative.is_absolute() or '..' in relative.parts or entry['path'] in listed:
            raise DeliveryError('REPLAY_MANIFEST_PATH_INVALID')
        listed.add(entry['path'])
        path = bundle / relative
        if not path.resolve().is_relative_to(bundle.resolve()):
            raise DeliveryError('REPLAY_MANIFEST_PATH_INVALID')
        if sha256(path.read_bytes()).hexdigest() != entry['sha256']:
            raise DeliveryError('REPLAY_HASH_MISMATCH')
    required = {'shared_cases.json', 'trials.json', 'gpt_reviews.json',
                'target_schema.json', 'protocol.json'}
    if not required.issubset(listed):
        raise DeliveryError('REPLAY_BINDING_INCOMPLETE')
    frozen_paths = set()
    if 'frozen_input_manifest.json' in listed:
        frozen = load_json(bundle / 'frozen_input_manifest.json')
        for entry in frozen['files']:
            relative = entry['path']
            if (relative not in listed or relative in frozen_paths
                    or sha256((bundle / relative).read_bytes()).hexdigest() != entry['sha256']):
                raise DeliveryError('REPLAY_FROZEN_INPUT_MISMATCH')
            frozen_paths.add(relative)
    case_rows = load_json(bundle/'shared_cases.json')['cases']
    cases = {r['comparison_unit_id']: r for r in case_rows}
    trials = load_json(bundle/'trials.json')['trials']
    reviews = load_json(bundle/'gpt_reviews.json')['reviews']
    protocol = load_json(bundle/'protocol.json')
    if (protocol.get('schema_version') == 'dgsi-refinement-protocol.v1'
            and 'frozen_input_manifest.json' not in listed):
        raise DeliveryError('REPLAY_BINDING_INCOMPLETE')
    if protocol.get('schema_version') == 'dgsi-refinement-protocol.v1':
        frozen_required = {'protocol.json', 'shared_cases.json', 'target_schema.json',
                           'review_prompt.json', 'coordinator/source_bindings.json',
                           'coordinator/source_selection.json', 'coordinator/l1_binding_manifest.json',
                           'fixtures/l1_collection.json', 'fixtures/l0_source_facts.json'}
        frozen_required.update(f'prompts/{arm}.json' for arm in protocol['method_ids'])
        if not frozen_required.issubset(frozen_paths):
            raise DeliveryError('REPLAY_FROZEN_COVERAGE_INCOMPLETE')
    if (protocol.get('max_semantic_regenerations') == 0
            and 'delivery_revisions.json' in listed):
        raise DeliveryError('REPLAY_REVISIONS_FORBIDDEN')
    arms = protocol['method_ids']
    curated_arm = protocol.get('curated_arm', 'M4')
    if curated_arm not in arms:
        raise DeliveryError('REPLAY_CURATED_ARM_INVALID')
    expected = {(unit, arm) for unit in cases for arm in arms}
    actual = [(r['comparison_unit_id'], r['arm']) for r in trials]
    if (not cases or not arms or len(cases) != len(case_rows)
            or len(set(arms)) != len(arms)
            or len(cases) != protocol['cases'] or len(arms) != protocol['methods']
            or len(trials) != protocol['planned_candidates']
            or len(actual) != len(set(actual)) or set(actual) != expected):
        raise DeliveryError('REPLAY_MATRIX_INCOMPLETE')
    _validate_replay_generations(bundle, listed, trials, cases)
    validator = Draft202012Validator(load_json(bundle/'target_schema.json'))
    def preview_row(row):
        case = cases[row['comparison_unit_id']]
        if (digest(case['user']) != row['shared_input_sha256']
                or case['shared_input_sha256'] != row['shared_input_sha256']):
            raise DeliveryError('REPLAY_INPUT_MISMATCH')
        validator.validate(row['formal_target'])
        return {'example_id': row['trial_id'], 'preview_only': True,
                         'export_authorized': False, 'split': None,
                         'data_classification': 'LITERATURE_DERIVED_SYNTHETIC',
                         'messages': [{'role': 'system', 'content': SYSTEM_CONTENT},
                                      {'role': 'user', 'content': json.dumps({**case['user'], 'instruction': row['instruction']},ensure_ascii=False)},
                                      {'role': 'assistant', 'content': json.dumps(row['formal_target'],ensure_ascii=False)}]}
    report = summarize_ai_reviews(trials, reviews)
    decisions = {r['trial_id']: r['decision'] for r in report['trials']}
    previews = [dict(preview_row(row), gpt_review_decision=decisions[row['trial_id']])
                for row in trials]
    curated = {r['trial_id']: p for r, p in zip(trials, previews)
               if r['arm'] == curated_arm and decisions[r['trial_id']] == 'AI_CONSENSUS_ACCEPT_DEV_ONLY'}
    revision_report = None
    if 'delivery_revisions.json' in listed:
        revision_bundle = load_json(bundle/'delivery_revisions.json')
        revisions = revision_bundle['revisions']
        revision_report = summarize_ai_reviews(revisions, revision_bundle['reviews'])
        originals = {row['trial_id']: row for row in trials}
        revised_parents = set()
        for row, decision in zip(revisions, revision_report['trials']):
            parent = originals.get(row.get('revision_of'))
            if (parent is None or row['trial_id'] in originals
                    or row['revision_of'] in revised_parents
                    or row['revision_of_candidate_sha256'] != candidate_digest(parent)
                    or row['arm'] != parent['arm']
                    or row['comparison_unit_id'] != parent['comparison_unit_id']
                    or row['shared_input_sha256'] != parent['shared_input_sha256']):
                raise DeliveryError('DELIVERY_REVISION_BINDING_INVALID')
            revised_parents.add(row['revision_of'])
            preview = dict(preview_row(row), gpt_review_decision=decision['decision'],
                           revision_of=row['revision_of'])
            curated.pop(row['revision_of'], None)
            if row['arm'] == curated_arm and decision['decision'] == 'AI_CONSENSUS_ACCEPT_DEV_ONLY':
                curated[row['trial_id']] = preview
    report.update({'decision': 'RECORDED_DEVELOPMENT_RUN_REPLAYED', 'model_calls_this_run': 0,
                   'new_generations_this_run': 0, 'preview_records': len(previews),
                   'case_count': len(cases), 'verified_replay_files': len(listed),
                   'curated_arm': curated_arm,
                   'curated_dgsi_preview_records': len(curated),
                   'delivery_revision_review': revision_report,
                   'primary_comparison_changed_by_delivery_revisions': False})
    save_delivery(output, {'preview_messages.jsonl': previews,
                  'dgsi_preview_messages.jsonl': [p for p, r in zip(previews,trials) if r['arm']==curated_arm],
                  'dgsi_curated_preview_messages.jsonl': sorted(curated.values(),key=lambda p:p['example_id']),
                  'gpt_review_report.json': report,
                  'source_and_generation_manifest.json': manifest})
    return report
