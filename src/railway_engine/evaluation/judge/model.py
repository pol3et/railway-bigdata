"""Subscription CLI adapters; one isolated, tool-free call per item."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from types import SimpleNamespace

from .contracts import HERE, REPO, VERDICT_SCHEMA


class ModelUnavailable(RuntimeError):
    pass


class BothModelsUnavailable(ModelUnavailable):
    pass


def independent(grader, answering_models):
    if not answering_models or not all(answering_models):
        raise ValueError('answering model identity is required to verify an independent judge')
    def family(model):
        model = model.lower().replace('_', '-').split('/')[-1]
        if 'sonnet' in model:
            return 'sonnet'
        return model
    if family(grader) in {family(m) for m in answering_models}:
        raise ValueError('grader must be independent of the answering model')


class ModelCLI:
    def __init__(self, backend, *, timeout=120):
        self.backend = backend
        self.timeout = timeout
        self.model = 'sonnet' if backend == 'claude' else 'gpt-6.1-sol'
        self.version = None
        self.unavailable = []

    def get_version(self):
        if self.version is None:
            try:
                p = subprocess.run([self.backend, '--version'], capture_output=True, text=True, timeout=10)
                if p.returncode:
                    raise ModelUnavailable(f'{self.backend} --version exit={p.returncode}: {p.stderr.strip()[:1000]}')
                self.version = p.stdout.strip()
            except (OSError, subprocess.TimeoutExpired) as exc:
                raise ModelUnavailable(f'{self.backend} --version: {exc}') from exc
        return self.version

    def __call__(self, prompt):
        if self.backend == 'claude':
            return self._claude(prompt)
        return self._codex(prompt)

    def _run(self, args, prompt, **kwargs):
        try:
            p = subprocess.run(args, input=prompt, capture_output=True, text=True, timeout=self.timeout, **kwargs)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ModelUnavailable(f'{self.backend}: {exc}') from exc
        if p.returncode and '--json-schema' in (p.stderr or ''):
            raise ValueError('Claude rejected the output schema: ' + p.stderr.strip()[:1500])
        if p.returncode:
            raise ModelUnavailable(f'{self.backend} exit={p.returncode}: {(p.stderr or p.stdout).strip()[:1500]}')
        return p

    def _claude(self, prompt, *, schema=VERDICT_SCHEMA, system_prompt=None):
        args = ['claude', '-p', '--model', self.model, '--output-format', 'json', '--tools', '',
                '--strict-mcp-config', '--setting-sources', '', '--no-session-persistence',
                '--system-prompt', system_prompt or 'You grade railway answers. Use only the supplied data. No tools or outside context.',
                '--json-schema', json.dumps({k: v for k, v in schema.items() if k != '$schema'})]
        # Subscription only: never inherit API-key or cloud-provider routing.
        env = {k: v for k, v in os.environ.items() if k not in {
            'ANTHROPIC_API_KEY', 'ANTHROPIC_AUTH_TOKEN', 'ANTHROPIC_BASE_URL',
            'CLAUDE_CODE_USE_BEDROCK', 'CLAUDE_CODE_USE_VERTEX', 'CLAUDE_CODE_USE_FOUNDRY'}}
        envelope = json.loads(self._run(args, prompt, env=env).stdout)
        if envelope.get('is_error'):
            raise ModelUnavailable('claude error: ' + str(envelope.get('result'))[:1500])
        models = list(envelope.get('modelUsage', {}))
        value = envelope.get('structured_output')
        if value is None:
            value = json.loads(envelope.get('result', 'null'))
        return SimpleNamespace(value=value, model=','.join(models) or 'sonnet (unresolved alias)',
                               cost_usd=envelope.get('total_cost_usd'), usage=envelope.get('usage', {}))

    def _codex(self, prompt):
        # Keys never enter tracked scratch, and authentication stays in its original home.
        scratch = Path.home() / '.cache' / 'agents' / 'judge'
        scratch.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=scratch) as folder:
            last = Path(folder) / 'last.json'
            args = ['codex', 'exec', '-C', str(REPO), '--model', 'gpt-6.1-sol',
                    '--sandbox', 'read-only', '--skip-git-repo-check', '--ephemeral',
                    '--ignore-user-config', '--ignore-rules', '--json',
                    '-c', 'project_doc_max_bytes=0', '-c', 'web_search="disabled"',
                    '--disable', 'shell_tool', '--disable', 'apps', '--disable', 'plugins',
                    '--disable', 'multi_agent', '--disable', 'multi_agent_v2', '--disable', 'image_generation',
                    '--output-schema', str(HERE / 'verdict.schema.json'),
                    '--output-last-message', str(last), '-']
            p = self._run(args, prompt)
            usage = {}
            for line in p.stdout.splitlines():
                event = json.loads(line)
                if event.get('type') == 'turn.completed':
                    usage = event.get('usage', {})
            try:
                value = json.loads(last.read_text())
            except OSError as exc:
                raise ValueError('codex did not produce a final verdict') from exc
            return SimpleNamespace(value=value, model='gpt-6.1-sol', cost_usd=None, usage=usage)


class SubscriptionJudge:
    """Fallback only on CLI unavailability, never on a valid or invalid verdict."""
    def __init__(self, answering_models, *, timeout=120):
        self.answering_models = answering_models
        self.timeout = timeout
        self.backend = ModelCLI('claude' if shutil.which('claude') else 'codex', timeout=timeout)
        independent(self.backend.model, answering_models)
        self.unavailable = []
        try:
            self.backend.get_version()
        except ModelUnavailable as exc:
            if self.backend.backend != 'claude':
                raise BothModelsUnavailable(str(exc)) from exc
            self._fallback(exc)

    def _fallback(self, exc):
        self.unavailable.append(str(exc))
        self.backend = ModelCLI('codex', timeout=self.timeout)
        independent(self.backend.model, self.answering_models)
        try:
            self.backend.get_version()
        except ModelUnavailable as fallback:
            raise BothModelsUnavailable('Neither CLI is available. Claude: ' + str(exc) + '; Codex: ' + str(fallback)) from fallback

    @property
    def model(self):
        return self.backend.model

    @property
    def version(self):
        return self.backend.version

    def __call__(self, prompt):
        try:
            result = self.backend(prompt)
        except ModelUnavailable as exc:
            if self.backend.backend != 'claude':
                raise BothModelsUnavailable('Codex unavailable; prior Claude errors: ' + repr(self.unavailable) + '; ' + str(exc)) from exc
            self._fallback(exc)
            try:
                result = self.backend(prompt)
            except ModelUnavailable as fallback:
                raise BothModelsUnavailable('Neither CLI can run non-interactively. Claude: ' + str(exc) + '; Codex: ' + str(fallback)) from fallback
        independent(result.model, self.answering_models)
        return result
