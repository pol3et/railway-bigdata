"""Required-tool interpretation followed by bounded, typed compilation.

Only metadata enters the model. All values, arithmetic and publication remain
behind scoped host ports. There is no text parser or grammar fallback here.
"""
from copy import deepcopy
from dataclasses import dataclass, field
import json
from jsonschema import ValidationError

from railway_engine.ask.compile import CompileError, InvalidProposal, apply_patch
from railway_engine.rules import load_registry
from railway_engine.rules.types import SkillPolicy
from .ports import TurnFailure


def plan_tools(*args, **kwargs):
    from railway_engine.ask.wire import plan_tools as definitions
    return definitions(*args, **kwargs)


def decode_plan_call(name, arguments, **kwargs):
    from railway_engine.ask.wire import decode_plan_call as decode
    return decode(name, arguments, **kwargs)


@dataclass
class PlanOutcome:
    frozen: object = None
    options: list = field(default_factory=list)
    switch: str | None = None
    question: str | None = None
    base_ask: dict | None = None
    context: dict | None = None
    compile_context: dict | None = None
    partial_reason: str | None = None
    explanations: list = field(default_factory=list)
    qualification: str | None = None
    not_held: dict | None = None
    unavailable: dict | None = None
    coverage_answer: dict | None = None


def policy_for(skill_run):
    skill = skill_run.skill
    return SkillPolicy(skill.id, skill.version, tuple(skill.operations), tuple(skill.rules), skill.pins_sha256)


def metadata(catalogue):
    # Only identities and definitions enter the planning prompt. Internal
    # series, review history and compiler policy rows can exceed the gateway's
    # conservative context bound. Catalogue tools supply scoped availability.
    columns={
        'metrics':('id','metric_key','label','description','definition'),
        'semantics':('id','unit_code','unit_dimension','measure_kind','time_rollup','geo_rollup','additive_axes'),
        'bindings':('binding_key','metric_id','frequency','publisher_id','publisher_label','semantics_id','comparability_class','native_filter'),
        'terms':('term','language','target_kind','target_key','is_default'),
    }
    return {key:[{field:deepcopy(row[field]) for field in fields if field in row}
                 for row in catalogue[key] if row.get('status','accepted')=='accepted']
            for key,fields in columns.items() if key in catalogue}


def tool_history(messages, call, result):
    messages.extend([
        dict(role='assistant', content=None, tool_calls=[dict(id=call['call_id'], type='function',
            function=dict(name=call['name'], arguments=json.dumps(call['arguments'])))]),
        dict(role='tool', tool_call_id=call['call_id'], content=json.dumps(result, default=str)),
    ])


async def plan_statistics(ports, request, ctx, *, turn, observation, skill_run, trusted_context, base=None,
                          second_choice=None, route_lookups=()):
    catalogue = await ports.planning_context(ctx)
    policy = policy_for(skill_run)
    if skill_run.skill.id == 'refusal':
        from railway_engine.skills.registry import default_registry
        from railway_engine.skills.run import SkillRun
        from dataclasses import replace
        policy = policy_for(SkillRun(replace(skill_run.selection, skill=default_registry().active['statistics'])))
    rule_digest = load_registry().digest
    observation.record['skill_id'] = observation.record['skill_id'] or skill_run.skill.id
    observation.record['pins'].update(catalogue=catalogue.lookup_sha256, rules=rule_digest)
    question = request['message']['text']
    compile_context = dict(question=question, trusted_context=deepcopy(trusted_context))
    # The catalogue's display label is an exact identity witness. Some labels
    # are absent from its separate term table; keep that host proof explicit
    # rather than manufacturing a correction whose undo cannot be represented.
    from railway_engine.catalogue.service import normalize
    exact_labels={metric['metric_key']:metric['label'] for metric in catalogue.catalogue.get('metrics',[])
        if metric.get('status')=='accepted' and metric.get('label') and normalize(metric['label']) in normalize(question)}
    if exact_labels:
        compile_context['trusted_context']['catalogue.exact_label']=list(exact_labels)
    selected = ({key: deepcopy(base[key]) for key in ('stored_ask_ref', 'ask')}
                if base and all(key in base for key in ('stored_ask_ref', 'ask')) else None)
    from railway_engine.runtime.routing.service import selection_metadata
    selected_charts = selection_metadata(base.get('selected_charts', [])) if base else []
    trusted_context = deepcopy(trusted_context)
    for index, item in enumerate(selected_charts):
        current = item['chart']
        key = 'selection.'+str(index+1)
        item['origin_key'] = key
        proof = [*current['countries'], current['period_from'], current['period_to'],
                 current['period_from']+'/'+current['period_to']]
        proof.extend(value for source in current['sources'] for value in source.values())
        for source in current['sources']:
            for binding in catalogue.catalogue.get('bindings', []):
                if (source.get('binding_id') and source['binding_id'] in (binding.get('binding_key'), binding.get('id'))
                        and binding.get('status','accepted') == 'accepted' and binding.get('publisher_id')):
                    proof.append(binding['publisher_id'])
        trusted_context[key] = list(dict.fromkeys(proof))
        compile_context['trusted_context'][key] = deepcopy(trusted_context[key])
    # Keep all metadata and examples while reserving space for bounded repairs.
    messages = [dict(role='system', content=skill_run.instructions),
        dict(role='system', content=json.dumps(dict(catalogue=metadata(catalogue.catalogue),
            lookup_sha256=catalogue.lookup_sha256, trusted_context=trusted_context,
            selected_ask=selected, selected_charts=selected_charts, references=getattr(ports,'conversation_references',()),
            recipes=list(getattr(skill_run.skill, 'recipes', ()))), default=str, separators=(',', ':')))]
    if selected_charts or getattr(ports, 'conversation_references', ()):
        messages.append(dict(role='system', content=
            'Bind each requested field before constructing the Ask: explicit values in the current question override '
            'selected_charts, selected_ask and references. In particular, a newly requested period replaces the '
            'remembered period; never copy chart years over an explicit new year. Inherit only fields the current '
            'question leaves unspecified. For country ordinals, use country_positions in the relevant comparison '
            'reference (position is one-based), never alphabetical chart order or the clicked cell. An opening '
            'comparison refers to the earliest matching reference; otherwise use the latest relevant comparison. '
            'Each reference series carries its own country, measure, period, frequency and publisher. Use that '
            "reference's origin_key only for inherited fields; explicit replacements use the current question as proof."))
    if selected_charts:
        messages.append(dict(role='system', content=
            'selected_charts is checked current state, even without a selected_ask. '
            'Resolve the current request first: explicit changes override all remembered scope. '
            'Inherit only unspecified fields from the displayed scope, using origin_key for those fields. '
            'Keep explicit values grounded in the current question. Country ordinals come from ordered comparison '
            'references, not sorted chart countries. Context origin_keys and conversation run_ids are '
            'never Ask IDs. A new statistics question needs a complete Ask; patches require the exact '
            'selected_ask.stored_ask_ref.'))
    if selected_charts and all(c.get('kind') == 'widget' for c in selected_charts):
        messages.append(dict(role='system', content=
            'selected_charts describes the current approved chart; selected_ask can predate its edits. '
            'If this request only changes its countries/series, periods or type, use wrong_skill widget-edit '
            'immediately when offered as second choice, before lookups or submit_plan. Adding a country for '
            'the same years is a chart edit. Preserve its other parts through that approved edit. '
            'Use statistics plans for new analyses or calculations.'))
    # Checked context precedes the active request; it supplies defaults rather
    # than replacing the user's requested changes with the saved chart's scope.
    messages.append(dict(role='user', content=question))
    seen = set()
    lookup_cache = {}
    last_ask = None
    violations = []
    last_failure_code = 'PLANNING_FAILED'
    last_failure = None
    alternative_ids = []
    unheld_labels = []
    def remember_lookup(result):
        for lookup in result.get('results', []):
            for candidate in lookup.get('candidates', []):
                if candidate.get('held') is True and candidate['id'] not in alternative_ids:
                    alternative_ids.append(candidate['id'])
                if (lookup.get('kind') == 'geo' and candidate.get('held') is False
                        and candidate.get('evidence', {}).get('match') in ('exact_name', 'exact_code')
                        and candidate['label'] not in unheld_labels):
                    unheld_labels.append(candidate['label'])
                    compile_context['trusted_context'].setdefault('catalogue.unheld', []).append(candidate['id'])
    for lookup in route_lookups:
        remember_lookup(lookup['result'])
    if route_lookups:
        messages.append(dict(role='system', content=json.dumps(dict(route_lookups=route_lookups,
            alternative_context={'catalogue.alternative':alternative_ids},
            instruction='Alternative context is only for explicit ask_user or decline alternatives; never silently substitute a submitted plan.'), default=str, separators=(',', ':'))))
    first = True
    held_handoff = False
    phase = 'plan'
    proposal_repairs = 0
    rejected_plans = set()
    declared_request = None

    def signature(value):
        # Origin/prose and explicit default input do not make a repair new.
        def canonical(node):
            if isinstance(node,list): return [canonical(v) for v in node]
            if not isinstance(node,dict): return node
            return {k:canonical(v) for k,v in node.items() if k not in ('origin','assumptions','not_applied','requested')
                    and not (k=='from' and isinstance(v,dict)) and not (k=='input' and v is None)}
        result=deepcopy(value)
        for index,step in enumerate(result.get('steps',[])):
            default={'kind':'native','index':0} if index==0 else {'kind':'step','index':index-1}
            if step.get('input')==default: step.pop('input')
        return json.dumps(canonical(result),sort_keys=True)

    async def checked_partial(ask, reason):
        # Keep original measures, periods, places, references and units. Remove
        # only the unexecutable calculation; record the exact omitted request.
        partial=deepcopy(ask)
        partial.update(steps=[], outputs=[{'show':'series'}])
        partial.pop('requested',None)
        message = getattr(last_failure,'user_message',
            'I could not validate the requested calculation. I can show the checked observed values instead.')
        partial['not_applied']=list(partial.get('not_applied',[]))+[
            dict(text=message[:240],why='unsupported_operation' if getattr(last_failure,'unsupported',True) else 'not_understood')]
        try:
            checked=await compile_value(partial)
        except CompileError:
            raise TurnFailure(('NO_PROGRESS:'+reason)[:120],message) from None
        if checked.pipeline.coverage['observed']<1:
            raise TurnFailure(('NO_PROGRESS:'+reason)[:120],message)
        observation.compiled(checked.pipeline)
        return PlanOutcome(frozen=checked,context=ctx,compile_context=deepcopy(compile_context),partial_reason=reason)

    async def compile_value(ask):
        checked=deepcopy(ask)
        codes={item['code'] for item in catalogue.lookup_data.get('geographies',{}).get('geographies',[])}
        for key in ('geos','highlight','references'):
            for entity in checked.get(key,[]):
                heard=entity.get('from',{}).get('heard')
                if heard in codes and entity['id']!=heard:
                    # A canonical catalogue ID is an identity witness, not a
                    # fuzzy label that can be silently bound to another ID.
                    raise CompileError('P-ENT-1')
        for measure in checked.get('measures',[]):
            heard=measure.get('from',{}).get('heard')
            label=exact_labels.get(measure.get('metric'))
            if heard and label and normalize(heard)==normalize(label) and heard in question:
                measure['from']={'context':'catalogue.exact_label'}
        return await ports.preview_statistics(ctx, checked, **compile_context, skill=policy)

    option_explanations = []

    def explain_rejection(exc):
        for violation in exc.violations:
            sentence = violation.get('user_sentence')
            if sentence and sentence not in option_explanations:
                option_explanations.append(sentence)

    async def checked_options(ask, candidates, *, model_labels=False, invalid_proposals=None):
        options = []
        signatures = set()
        for candidate in candidates:
            patch = candidate['patch']
            signature = json.dumps(patch, sort_keys=True)
            if signature in signatures:
                continue
            signatures.add(signature)
            try:
                frozen = await compile_value(apply_patch(ask, patch))
            except InvalidProposal as exc:
                if invalid_proposals is not None:
                    invalid_proposals.append(exc)
                continue
            except CompileError as exc:
                explain_rejection(exc)
                continue
            if frozen.pipeline.coverage['observed'] < 1:
                continue
            label = 'Use: '+frozen.pipeline.understood_as if model_labels else candidate['label']
            options.append(dict(id=candidate['id'], label=label, patch=deepcopy(patch), frozen=frozen,
                                safe=candidate.get('safe', False)))
            if len(options) == 4:
                break
        return options

    async def recovery(*, deadline_limited=False):
        candidates = [fix for violation in violations for fix in violation.get('fix_options', [])]
        options = await checked_options(last_ask, candidates) if last_ask is not None else []
        qualification = ('There is not enough time for another model repair. Showing only checked recovery choices.'
                         if deadline_limited else None)
        if not options:
            if last_ask is not None:
                try:
                    outcome = await checked_partial(last_ask, last_failure_code)
                except TurnFailure:
                    pass  # Preserve the deadline/planning cause when no partial is checkable.
                else:
                    outcome.qualification = ('There is not enough time for another model repair. Showing checked native evidence; the requested calculation remains unapplied.'
                                             if deadline_limited else None)
                    return outcome
            raise TurnFailure('TIMEOUT' if deadline_limited else 'PLANNING_FAILED',
                'No checked recovery is available within the remaining time.' if deadline_limited else
                'The proposed scope has no checked recovery choices.')
        from .questions import exact_patch
        for safe in (option for option in options if option['safe']):
            alternatives = [option for option in options if option is not safe]
            if not alternatives:
                continue  # Keep the explicit choice if an undo cannot be offered.
            try:
                alternative = exact_patch(safe['frozen'].pipeline.ask, alternatives[0]['frozen'].pipeline.ask)
                repaired = deepcopy(safe['frozen'].pipeline.ask)
                repaired.setdefault('assumptions', []).append(dict(code='CHECKED_PLAN_REPAIR',
                    text=('Using the checked repair: '+safe['label'])[:240], material=True, alternative=alternative))
                from railway_engine.ask.requirements import check_requested
                check_requested(repaired, required='ask.requested' in getattr(skill_run,'checks',{}),
                                pipeline=safe['frozen'].pipeline)
                fixed = await compile_value(repaired)
            except ValueError:
                continue
            observation.compiled(fixed.pipeline)
            return PlanOutcome(frozen=fixed, context=ctx, compile_context=deepcopy(compile_context),
                qualification=qualification.replace('recovery choices', 'results from a safe repair') if qualification else None)
        return PlanOutcome(options=options, question='Choose a checked way to answer this question.',
            base_ask=last_ask, context=ctx, compile_context=deepcopy(compile_context), qualification=qualification)

    while True:
        turn.check()
        if phase == 'repair' and not turn.model_fits('repair'):
            return await recovery(deadline_limited=True)
        allowed_second = second_choice if first and not turn.switches else None
        definitions = [tool for tool in plan_tools(policy.operations, phase=phase, second_choice=allowed_second)
                       if tool['name'] in skill_run.tools
                       and (not held_handoff or tool['name'] == 'wrong_skill')]
        if selected is None:
            for definition in definitions:
                if definition['name'] == 'submit_plan':
                    definition['parameters'].setdefault('properties', {}).update(
                        patch={'type':'null'}, base_ref={'type':'null'})
        notes=getattr(skill_run.skill,'manifest',{}).get('tools',{}).get('notes',{})
        for definition in definitions:
            if definition['name'] in notes: definition['description']=notes[definition['name']]
        names = {tool['name'] for tool in definitions}
        started = turn.elapsed_ms
        phase_row = dict(phase=phase, attempt=len(turn.models)+1, tool_name='', model_attempt_id=None,
            lookup_sha256=catalogue.lookup_sha256, snapshot_sha256=None, pipeline_sha256=None,
            rule_digest=rule_digest, accepted=False, violation_codes=[], elapsed_ms=0, cost_micro_usd=None)
        model_before = len(turn.models)
        try:
            reply = await ports.complete(messages, definitions, ctx, len(turn.models), phase=phase, tool_choice='required')
            phase_row['cost_micro_usd'] = reply.get('cost', {}).get('settled')
            if phase_row['cost_micro_usd'] is None:
                raise TurnFailure('USAGE_UNKNOWN', 'Provider usage is incomplete; the reservation is retained.')
            call = reply.get('tool_call')
            if (not isinstance(call, dict) or reply.get('tool_calls') or call.get('name') not in names
                    or not isinstance(call.get('call_id'), str) or not call['call_id']):
                raise TurnFailure('INVALID_MODEL_OUTPUT', 'The model did not return one permitted typed call.')
            if call['call_id'] in seen:
                raise TurnFailure('NO_PROGRESS', 'A repeated tool call stopped exploration.')
            seen.add(call['call_id'])
            name = call['name']
            phase_row['tool_name'] = name
            try:
                args = decode_plan_call(name, call.get('arguments'), second_choice=allowed_second)
            except (ValueError, TypeError, KeyError):
                raise TurnFailure('INVALID_MODEL_OUTPUT', 'The planning call does not match its contract.') from None
            if name not in ('catalogue_search', 'catalogue_coverage'):
                first = False
            ctx = await ports.record(ctx, 0, name, args)
            if name in ('catalogue_search', 'catalogue_coverage'):
                from railway_engine.catalogue.service import CatalogueError
                lookup_key = json.dumps([name,args],sort_keys=True)
                repeated = lookup_key in lookup_cache
                if repeated:
                    result = deepcopy(lookup_cache[lookup_key])
                else:
                    try:
                        result = await ports.catalogue_lookup(ctx, name, args)
                    except CatalogueError as exc:
                        result = dict(ok=False,code=exc.code,
                            available_frequencies=sorted({b['frequency'] for b in catalogue.catalogue.get('bindings',[])}),
                            instruction='Use accepted metric IDs and held frequencies from the catalogue. '
                                'An unavailable scope needs a coverage limitation or a checked alternative, not repeated lookup.')
                    lookup_cache[lookup_key] = deepcopy(result)
                observation.record['lookups'].append(dict(tool_name=name, arguments=deepcopy(args), result=deepcopy(result)))
                phase_row['accepted'] = True
                if name == 'catalogue_search':
                    remember_lookup(result)
                if (name == 'catalogue_coverage' and skill_run.skill.id == 'refusal'
                        and allowed_second == 'statistics' and result.get('cells_observed', 0) > 0):
                    # The model supplied a typed scope and the frozen host
                    # found cells. Refusal has no execution grant; require its
                    # already authorized destination rather than publish absence.
                    held_handoff = True
                tool_history(messages, call, dict(result=result,repeated=repeated,
                    alternative_context={'catalogue.alternative': alternative_ids},
                    instruction='Use this context only for explicit ask_user or decline alternatives. It never authorizes a silent submit_plan substitution.'))
                continue
            tool_index = turn.tool(name)
            invalid_proposals = []
            try:
                if name == 'wrong_skill':
                    phase_row['accepted'] = True
                    return PlanOutcome(switch=args['skill_id'], context=ctx)
                if name == 'report_not_held':
                    from .not_held import check_missing_measure
                    try:
                        missing = check_missing_measure(args, catalogue, question)
                    except TurnFailure as exc:
                        # Invalid geography/span is not authority for discovery.
                        # Preserve the user's request without publishing the
                        # model's unsupported absence claim or invented country.
                        observation.failed_check('not_held_scope', exc.code)
                        from .unavailable import scope_answer
                        phase_row['accepted'] = True
                        measure = getattr(exc, 'measure', None)
                        return PlanOutcome(context=ctx, unavailable=scope_answer(question, missing_measure=measure))
                    frozen = None
                    if args['answerable_ask'] is not None:
                        from railway_engine.ask.requirements import check_requested
                        try:
                            check_requested(args['answerable_ask'], required=True)
                            frozen = await compile_value(args['answerable_ask'])
                            check_requested(args['answerable_ask'], pipeline=frozen.pipeline)
                        except CompileError as exc:
                            # A bad optional plan must not erase checked missing
                            # coverage. Offer checked choices instead of executing.
                            observation.failed_check('answerable_scope', exc.code)
                            frozen = None
                        if skill_run.skill.id == 'refusal':
                            # Refusal can only offer checked destination choices.
                            # Mixed execution requires the existing wrong_skill
                            # switch before a terminal planning call. Preserve
                            # coverage if the model missed that instruction.
                            frozen = None
                    if frozen is not None:
                        observation.compiled(frozen.pipeline)
                    phase_row['accepted'] = True
                    return PlanOutcome(frozen=frozen, context=ctx, compile_context=deepcopy(compile_context),
                                       not_held=missing)
                if name == 'submit_plan':
                    if args['patch'] is not None:
                        if selected is None or args['base_ref'] != selected['stored_ask_ref']:
                            raise TurnFailure('UNAVAILABLE', 'The selected saved reading is unavailable.')
                        original = base['compile_context']
                        retained_question = original['question']+'\n'+question
                        if len(retained_question) > 20000:
                            raise TurnFailure('INVALID_ARGUMENT', 'This saved reading has reached its context limit. Start a new question.')
                        compile_context = dict(question=retained_question,
                            trusted_context=deepcopy(original['trusted_context']) | deepcopy(trusted_context))
                        last_ask = apply_patch(base['ask'], args['patch'])
                    else:
                        last_ask = args['ask']
                    from railway_engine.ask.catalogue import native_aggregate_scope
                    aggregate_ids = {g['code'] for g in catalogue.lookup_data.get('geographies', {}).get('geographies', []) if not g.get('iso')}
                    last_ask = native_aggregate_scope(last_ask, aggregate_ids)
                    try:
                        from railway_engine.ask.requirements import check_requested, check_declaration, retain_requested
                        from railway_engine.calculations.unit_scales import UNITS
                        unit_codes = set(UNITS) | {s['unit_code'] for s in catalogue.catalogue.get('semantics',[])}
                        unit_codes.update(s['unit_code'] for s in catalogue.catalogue.get('series',[]) if s.get('unit_code'))
                        unit_codes.update(('percent','ratio','index','rank','count'))
                        if declared_request is None and last_ask.get('requested'):
                            declared_request=deepcopy(last_ask['requested'])
                        if declared_request is not None:
                            declared_request=retain_requested(declared_request,last_ask.get('requested') or [],unit_codes)
                            last_ask=deepcopy(last_ask)|{'requested':deepcopy(declared_request)}
                        check_declaration(last_ask,unit_codes,available=('series',*policy.operations))
                        check_requested(last_ask, required='ask.requested' in getattr(skill_run,'checks',{}))
                        frozen = await compile_value(last_ask)
                        check_requested(last_ask, pipeline=frozen.pipeline)
                    except InvalidProposal:
                        raise
                    except CompileError as exc:
                        from .period_coverage import coverage_answer
                        coverage = coverage_answer(exc,last_ask)
                        if coverage is not None:
                            phase_row['accepted'] = True
                            observation.failed_check('period_not_held',exc.code)
                            return PlanOutcome(context=ctx,compile_context=deepcopy(compile_context),coverage_answer=coverage)
                        last_failure = exc
                        last_failure_code = exc.code
                        violations = exc.violations
                        codes = list(dict.fromkeys(v['rule'] for v in violations)) or [exc.code]
                        observation.rejected(codes)
                        observation.failed_check('plan_compile', exc.code)
                        phase_row['violation_codes'] = codes
                        tool_history(messages, call, dict(accepted=False, violations=violations, code=exc.code,
                            **({'request_coverage':exc.feedback} if hasattr(exc,'feedback') else {})))
                        key=signature(last_ask)
                        if key in rejected_plans:
                            outcome=await checked_partial(last_ask,exc.code)
                            phase_row.update(accepted=True,snapshot_sha256=outcome.frozen.pipeline.snapshot_sha256,
                                             pipeline_sha256=outcome.frozen.pipeline.sha256)
                            return outcome
                        rejected_plans.add(key)
                        if turn.repairs < 2:
                            phase = 'repair'
                            continue
                        outcome = await recovery()
                        if outcome.frozen is not None:
                            phase_row.update(accepted=True, snapshot_sha256=outcome.frozen.pipeline.snapshot_sha256,
                                             pipeline_sha256=outcome.frozen.pipeline.sha256)
                        return outcome
                    observation.compiled(frozen.pipeline)
                    phase_row.update(accepted=True, snapshot_sha256=frozen.pipeline.snapshot_sha256,
                                     pipeline_sha256=frozen.pipeline.sha256)
                    return PlanOutcome(frozen=frozen, context=ctx, compile_context=deepcopy(compile_context))
                if name == 'ask_user':
                    compile_context['trusted_context'] = compile_context['trusted_context'] | {
                        'catalogue.alternative': list(alternative_ids)}
                    options = await checked_options(args['base_ask'], args['options'], model_labels=True,
                                                    invalid_proposals=invalid_proposals)
                    if not options:
                        if invalid_proposals:
                            raise invalid_proposals[0]
                        raise TurnFailure('NO_VALID_OPTIONS', 'The question has no checked choices.')
                    phase_row['accepted'] = True
                    from .questions import clarification_question
                    return PlanOutcome(options=options, question=clarification_question(options), base_ask=args['base_ask'], context=ctx,
                                       compile_context=deepcopy(compile_context), explanations=option_explanations[:8])
                # A decline can only expose alternatives that compile against
                # this turn's actual held catalogue and cells.
                compile_context['trusted_context'] = compile_context['trusted_context'] | {
                    'catalogue.alternative': list(alternative_ids)}
                options = []
                from .unavailable import scope_answer
                from railway_engine.rules.answer import alternative_context
                compile_context['trusted_context']['catalogue.explicit_alternative'] = alternative_context(catalogue)
                for index, alternative in enumerate(args['alternatives']):
                    try:
                        from railway_engine.rules.answer import alternative_defaults
                        frozen = await compile_value(alternative_defaults(alternative['ask'], explicit=True))
                    except InvalidProposal as exc:
                        invalid_proposals.append(exc)
                        continue
                    except CompileError as exc:
                        explain_rejection(exc)
                        continue
                    except ValidationError:
                        # An optional alternative can carry a stale/invalid
                        # requested-output declaration. It cannot erase the
                        # limitation or authorize publication of that option.
                        observation.failed_check('alternative_schema', 'Invalid alternative declaration')
                        continue
                    if frozen.pipeline.coverage['observed']:
                        options.append(dict(id=f'alternative-{index}', label='Use: '+frozen.pipeline.understood_as,
                                            ask=deepcopy(alternative['ask']), frozen=frozen))
                    if len(options) == 2:
                        break
                if not options and invalid_proposals:
                    raise invalid_proposals[0]
                phase_row['accepted'] = True
                disclosure = ' '.join(label+' is not held.' for label in unheld_labels[:3])
                return PlanOutcome(options=options, context=ctx, unavailable=scope_answer(question, proven=bool(unheld_labels)),
                                   question=(disclosure+' ' if disclosure else '')+'Choose a checked rail alternative.',
                                   compile_context=deepcopy(compile_context), explanations=option_explanations[:8])
            except InvalidProposal as exc:
                observation.rejected([exc.code])
                observation.failed_check('plan_schema', exc.code)
                phase_row['violation_codes'] = [exc.code]
                tool_history(messages, call, dict(accepted=False, violations=exc.violations, code=exc.code))
                if proposal_repairs < 1 and turn.repairs < 2:
                    proposal_repairs += 1
                    phase = 'repair'
                    continue
                raise TurnFailure('PLANNING_FAILED', 'The proposed scope is invalid and no checked alternative is available.') from exc
            finally:
                turn.tool_result(tool_index, 'completed' if phase_row['accepted'] else 'rejected')
        except BaseException as exc:
            receipt = getattr(exc, 'model_cost', None)
            if receipt is not None:
                phase_row['cost_micro_usd'] = receipt.get('settled')
            if phase == 'repair' and getattr(exc, 'code', None) == 'TIMEOUT' and not turn.cancel.is_set():
                return await recovery(deadline_limited=True)
            raise
        finally:
            if len(turn.models) > model_before:
                phase_row['model_attempt_id'] = turn.models[-1]['attempt_id']
                phase_row['elapsed_ms'] = turn.elapsed_ms-started
                observation.record['phases'].append(phase_row)
