"""Compare hosted settings with the unchanged live QA questions and oracles.

Run one setting against an already qualified isolated stack. Media belongs in
the external data root. Earlier rounds stay in the ledger but do not consume
this experiment's separate authorization. No application guard is changed.
"""
import asyncio
from copy import deepcopy
import json
import os
from pathlib import Path
import statistics
import subprocess
from uuid import UUID

from playwright.async_api import async_playwright
from run_live import Live, SpendLimit, ledger, parser
from run_support import percentile


def replay_set(questions):
    kinds = ('lookup', 'compare', 'trend', 'full_range', 'rank', 'freight')
    return deepcopy(dict(
        J2=[next(c for c in questions['questions'] if 'J2' in c['journeys'] and c['kind'] == kind) for kind in kinds],
        J3=[c for c in questions['questions'] if c['id'] in ('gap-2', 'gap-4', 'gap-5', 'gap-10')],
        J4=questions['chart_actions'][:9],
        J6=[c for c in questions['questions'] if c['id'].startswith('doc-') and 'J6' in c['journeys']],
        J7=questions['conversations'][:2]))


def exposure(calls, scope=None, *, prefix='defense-model-'):
    return sum(c['cost_micro_usd'] + max(0, c['reserved_micro_usd']) for c in calls
               if c['budget_scope'] and c['budget_scope'].startswith(prefix)
               and (scope is None or c['budget_scope'] == scope))


def eligible(result):
    return (result['complete'] and result['median_s'] is not None and result['median_s'] <= 25
            and all(result['rates'].get(j, 0) >= threshold for j, threshold in
                    dict(J2=.95, J3=.90, J6=.75, J7=.80).items()))


class Replay(Live):
    def exposure(self, calls, scope=None):
        return exposure(calls, scope, prefix=self.scope_prefix)

    async def budget(self, page):
        calls = ledger(self.a.lane)
        # Include qualifications and retained unknown-usage reservations. The
        # next run may consume its full 40,000-micro-dollar admission allowance.
        if self.exposure(calls) + 40000 >= self.a.spend_cap_micro_usd:
            self.write('spend-stop.json', dict(exposure_micro_usd=self.exposure(calls), cap=self.a.spend_cap_micro_usd))
            raise SpendLimit('Experiment cap reached; no new question sent')
        scope = os.environ['RAIL_MODEL_BUDGET_SCOPE']
        if self.exposure(calls, scope) + 40000 >= 500000:
            url = page.url
            await page.goto('about:blank')
            self.scope_number += 1
            os.environ['RAIL_MODEL_BUDGET_SCOPE'] = self.initial_scope + '-' + str(self.scope_number)
            os.environ['RAIL_MODEL_SCOPE_CAP_MICRO_USD'] = str(min(500000, self.a.spend_cap_micro_usd - self.exposure(calls)))
            self.start_stack()
            await page.goto(url, wait_until='domcontentloaded')

    async def ask(self, page, case, **kwargs):
        # Save every conversation prefix before submission as well as the
        # original harness's after snapshot and submitted widget selection.
        if kwargs.get('fresh', True) is False:
            self.write(case['id'] + '-prefix.json', await self.snapshot(page))
        row = await super().ask(page, case, **kwargs)
        if row.get('run_id'):
            run = str(UUID(row['run_id']))
            query = """SELECT row_to_json(r) FROM (SELECT id::text,status,terminal_reason,route_plans,trace_artifact_sha,
                (SELECT coalesce(json_agg(t),'[]'::json) FROM (SELECT tool_name,allowed,prerequisites_checked,status,error_code,args,evidence_ids
                FROM conv.tool_call WHERE agent_run_id=conv.agent_run.id ORDER BY seq) t) AS tools
                FROM conv.agent_run WHERE id='""" + run + "'::uuid) r"
            result = subprocess.run(['docker', 'exec', self.a.lane + '-database-1', 'psql', '-U', 'rail_migrator', '-d', 'railway', '-At', '-c', query], capture_output=True, text=True, check=True)
            self.write(case['id'] + '-native-trace.json', json.loads(result.stdout))
        print('REPLAY', case['id'], row.get('correct'), row.get('latency_s'), row.get('cost_micro_usd'), flush=True)
        return row

    async def run(self):
        self.initial_scope = os.environ['RAIL_MODEL_BUDGET_SCOPE']
        reliability = getattr(self.a, 'planning_reliability', False)
        self.scope_prefix = 'defense-kplan-' if reliability else 'defense-model-'
        if not self.initial_scope.startswith(self.scope_prefix):
            raise ValueError('Use the assigned experiment scope prefix')
        self.scope_number = 1
        frozen = replay_set(self.questions)
        self.write('frozen-replay.json', frozen)
        (self.out / 'model-replay-source.py').write_bytes(Path(__file__).read_bytes())
        qualification = json.loads((Path(os.environ['RAIL_OUTPUT_ROOT']) /
                                    'checkpoint/stream/qualification/hosted.json').read_text())
        if (qualification['model_id'] != os.environ['RAIL_HOSTED_MODEL'] or
                qualification['reasoning_effort'] != os.environ['RAIL_HOSTED_REASONING_EFFORT']):
            raise ValueError('Qualified identity differs from the requested setting')
        self.write('qualification.json', qualification)
        baseline = os.environ.get('RAIL_REPLAY_BASELINE') == '1'
        async with async_playwright() as pw:
            paths = sorted((Path.home() / 'Library/Caches/ms-playwright').glob('chromium_headless_shell-*/chrome-headless-shell-mac-arm64/chrome-headless-shell'))
            options = dict(headless=True)
            if paths:
                options['executable_path'] = str(paths[-1])
            browser = await pw.chromium.launch(**options)
            page = await self.page(browser)
            await page.goto(self.a.url, wait_until='load')
            config = await (await page.request.get(self.a.url + '/api/configuration')).json()
            self.model = config.get('model')
            if self.model != os.environ['RAIL_HOSTED_MODEL']:
                raise ValueError('Configured model differs from requested model')
            self.write('configuration.json', config)
            self.write('setting.json', dict(model=self.model, reasoning_effort=os.environ['RAIL_HOSTED_REASONING_EFFORT'], baseline_guard_only=baseline))
            try:
                for case in frozen['J2']:
                    await self.ask(page, case)
                if not baseline:
                    for j in (('J3',) if reliability else ('J3','J6')):
                        for case in frozen[j]:
                            await self.ask(page, case)
                    for i, case in enumerate(frozen['J4']):
                        await self.ask(page, case, fresh=i == 0)
                    await self.attempt(page, 'J5', 'approvals', lambda: self.approvals(page, deepcopy(self.questions['scripted_statistics'])))
                    for conversation in frozen['J7']:
                        for i, case in enumerate(conversation['turns']):
                            await self.ask(page, case, fresh=i == 0)
                        before = await self.snapshot(page)
                        await page.reload(wait_until='domcontentloaded')
                        await page.locator('.conversation-turn').last.wait_for(timeout=15000)
                        after = await self.snapshot(page)
                        self.write(conversation['id'] + '-reload.json', dict(restored=before['user_messages'] == after['user_messages'] and before['parts'] == after['parts'], turns=len(after['user_messages'])))
                    if reliability:
                        languages = non_english_lookups(frozen['J2'][0])
                        self.write('language-questions.json', languages)
                        for case in languages:
                            await self.ask(page,case)
                    else:
                        self.demo_number = 1
                        await self.attempt(page, 'J11', 'demo-1', lambda: self.rehearsal(page))
            except SpendLimit as error:
                self.write('stopped.json', dict(reason=str(error)))
            finally:
                await browser.close()
                self.finish()

    def finish(self):
        calls = ledger(self.a.lane)
        self.write('ledger.json', calls)
        self.save_api_log()
        self.write('browser-errors.json', dict(console_errors=self.errors, http_5xx=self.http_errors))
        self.write('checks.json', self.checks)
        rows = [r for r in self.rows if r.get('model_calls')]
        journeys = {}
        for j in ('J2', 'J3', 'J4', 'J5', 'J6', 'J7', 'J11','language'):
            selected = [r for r in self.rows if j in r['journeys']
                        and (j != 'J4' or r['id'].startswith('chart-') and r['id'] != 'chart-1')]
            timings = [r['latency_s'] for r in selected if r.get('latency_s') is not None]
            journeys[j] = dict(n=len(selected), correct=sum(r.get('correct') is True for r in selected),
                               median_s=statistics.median(timings) if timings else None, p90_s=percentile(timings, .9))
        timings = [r['latency_s'] for r in rows if r.get('latency_s') is not None]
        own = [c for c in calls if c['budget_scope'] and (c['budget_scope'] == self.initial_scope or c['budget_scope'].startswith(self.initial_scope + '-'))]
        cost = sum(c['cost_micro_usd'] for c in own)
        expected = dict(J2=6) if os.environ.get('RAIL_REPLAY_BASELINE') == '1' else dict(J2=6, J3=4, J4=8, J5=4, J6=8, J7=40, J11=3)
        if getattr(self.a,'planning_reliability',False):
            expected=dict(J2=6,J3=4,J4=8,J5=4,J7=40,language=2)
        summary = dict(model=self.model, effort=os.environ['RAIL_HOSTED_REASONING_EFFORT'], journeys=journeys,
                       complete=all(journeys[j]['n'] == n for j, n in expected.items()),
                       median_s=statistics.median(timings) if timings else None, p90_s=percentile(timings, .9),
                       answered_turns=len(rows), settled_micro_usd=cost, exposure_micro_usd=self.exposure(own),
                       experiment_exposure_micro_usd=self.exposure(calls),
                       cost_per_answer_usd=cost / 1000000 / len(rows) if rows else None,
                       rates={j: journeys[j]['correct'] / journeys[j]['n'] if journeys[j]['n'] else 0 for j in journeys},
                       demo=self.checks.get('demo'))
        summary['eligible'] = eligible(summary)
        self.write('model-summary.json', summary)


def non_english_lookups(base):
    questions = dict(de='Wie hoch war laut Eurostat die jährliche Schienenpersonenverkehrsleistung in Tschechien 2016, in Millionen Personenkilometern?',
        hu='Mennyi volt Csehország éves vasúti személyszállítási teljesítménye 2016-ban az Eurostat szerint, millió utaskilométerben?')
    return [dict(deepcopy(base),id='language-'+language,journeys=['language'],question=question)
            for language,question in questions.items()]


if __name__ == '__main__':
    options=parser()
    options.add_argument('--planning-reliability',action='store_true')
    args = options.parse_args()
    if args.lane != ('d-plan' if args.planning_reliability else 'd-verify') or args.profile != 'hosted':
        raise SystemExit('This replay is confined to its assigned hosted lane')
    asyncio.run(Replay(args).run())
