import asyncio

from feina.config import Store
from feina.config.catalog import Credentials, RouteSettings, read_key

from .services import Service, View


class ApplyFailed(RuntimeError):
    def __init__(self, state, *, pending=False):
        super().__init__(
            "配置已保存，仍在应用" if pending else "配置已保存，应用失败，请检查服务后重试"
        )
        self.state = state


class Settings(View):
    store = Service(Store)
    vault = Service(Credentials)

    def __init__(self, lookup, policies, *, apply_timeout=130):
        super().__init__(lookup)
        self.policies = policies
        self.apply_timeout = apply_timeout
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
                result[key]["has_key"] = bool(
                    record.url and read_key(vault, record, key, account=store.credential_account)
                )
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
        if self.store[key].model_dump() != expected:
            return None
        return await self.update(key, value)

    async def update(self, key, body):
        store = self.store
        if key not in store.schemas:
            raise ValueError("未知配置项")
        if store.applying(key):
            raise ValueError("此配置分区正在应用，请等待后重试")
        policy = self.policies().get(key)
        body = body.copy()
        secret = body.pop("secret", None) if isinstance(policy, RouteSettings) else None
        record = store.schemas[key].model_validate(body)
        binding = store.binding(key)
        validate, apply, ready = binding
        if validate:
            validate(record)
        if isinstance(policy, RouteSettings):
            saved = policy.save(store, record, secret, self.optional(Credentials))
        else:
            try:
                saved = store.replace(key, record.model_dump())
            except OSError as exc:
                raise ValueError("配置文件保存失败") from exc
        revision = store.revision(key)
        self.failures.pop(key, None)
        if apply:

            async def finish():
                try:
                    await apply(saved)
                    store.mark_applied(key, revision, binding)
                except (Exception, asyncio.CancelledError):
                    self.failures[key] = revision
                    raise

            task = store.start_application(key, finish)
            done, _ = await asyncio.wait((task,), timeout=self.apply_timeout)
            if not done:
                raise ApplyFailed(self._status(store, key), pending=True)
            if task.cancelled():
                raise ApplyFailed(self._status(store, key))
            if exc := task.exception():
                raise ApplyFailed(self._status(store, key)) from exc
        elif ready:
            store.mark_applied(key, revision, binding)
        return saved.model_dump()
