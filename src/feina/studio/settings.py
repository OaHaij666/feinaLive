import asyncio

from feina.config import Store
from feina.config.catalog import Credentials, RouteSettings, read_key

from .services import Service, View


class ApplyFailed(RuntimeError):
    def __init__(self, state):
        super().__init__("配置已保存，应用失败，请检查服务后重试")
        self.state = state


class Settings(View):
    store = Service(Store)
    vault = Service(Credentials)

    def __init__(self, lookup, policies):
        super().__init__(lookup)
        self.policies = policies
        self.lock = asyncio.Lock()
        self.failures = {}

    def _status(self, store, key):
        saved = store.revision(key)
        last_applied = store.effective(key)
        active = store.binding(key)[2] is not None
        if last_applied == saved:
            state = "applied"
        elif active and self.failures.get(key) == saved:
            state = "failed"
        else:
            state = "pending" if active else "offline"
        return dict(
            state=state,
            saved_revision=saved,
            applied_revision=last_applied if state == "applied" else None,
            last_applied_revision=last_applied,
        )

    def application(self):
        store = self.optional(Store)
        return {key: self._status(store, key) for key in self.policies()} if store else {}

    async def describe(self):
        voices = await self._voices()
        store = self.store
        policies = self.policies()
        result = store.snapshot()
        vault = self.optional(Credentials)
        presets = {}
        for key, policy in policies.items():
            if isinstance(policy, RouteSettings):
                record = store[key]
                presets[key] = policy.options.describe()
                result[key]["has_key"] = bool(record.url and read_key(vault, record, key))
        return dict(
            current=result,
            voices=voices,
            presets=presets,
            application=self.application(),
        )

    async def _voices(self):
        store = self.store
        for key, policy in self.policies().items():
            binding = store.binding(key)
            if isinstance(policy, RouteSettings) and policy.list_voices and binding[2]:
                try:
                    voices = await policy.list_voices()
                except Exception:
                    return []
                if store.binding(key) == binding:
                    return voices
        return []

    async def compare_and_update(self, key, expected, value):
        async with self.lock:
            if self.store[key].model_dump() != expected:
                return None
            return await self._update(key, value)

    async def update(self, key, body):
        async with self.lock:
            return await self._update(key, body)

    async def _update(self, key, body):
        store = self.store
        if key not in store.schemas:
            raise ValueError("未知配置项")
        policy = self.policies().get(key)
        body = body.copy()
        secret = body.pop("secret", None) if isinstance(policy, RouteSettings) else None
        record = store.schemas[key].model_validate(body)
        binding = store.binding(key)
        validate, apply, ready = binding
        if validate:
            validate(record)
        if isinstance(policy, RouteSettings):
            policy.prepare(record, secret, self.optional(Credentials))
        saved = store.replace(key, record.model_dump())
        revision = store.revision(key)
        if ready:
            if apply:
                # Finish applying durable state even if the request is cancelled.
                task = asyncio.create_task(apply(saved))
                cancelled = None
                while not task.done():
                    try:
                        await asyncio.wait((task,))
                    except asyncio.CancelledError as exc:
                        cancelled = exc
                try:
                    task.result()
                except Exception as exc:
                    self.failures[key] = revision
                    if cancelled is not None:
                        raise cancelled from exc
                    raise ApplyFailed(self._status(store, key)) from exc
                if cancelled is not None:
                    store.mark_applied(key, revision, binding)
                    raise cancelled
            store.mark_applied(key, revision, binding)
        self.failures.pop(key, None)
        return saved.model_dump()
