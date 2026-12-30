"""Serialized operator intent, distinct from the kernel's observed lifecycle state."""

import asyncio
import logging
from uuid import uuid4

from feina.contracts.management import Conflict, Protected
from feina.kernel import Kernel, State

from .catalog import CATALOG, Feature
from .selection import PlanFile, Selection, SettingsRepair


class Management:
    def __init__(self, kernel: Kernel, data, service_changes):
        self.service_changes = service_changes
        self.kernel = kernel
        self.data = data
        self.plan = PlanFile(data)
        self.lock = asyncio.Lock()
        self.revision = uuid4().hex
        self.repairable = None
        self.loaded = {}

    async def start(self, environment, gateway, *, recover):
        self.features = {
            **CATALOG,
            "environment": Feature(
                environment, "运行环境", "宿主", "提供工作目录、端口和配置声明。"
            ),
            "gateway": Feature(
                gateway, "网页网关", "宿主", "提供工作台、直播页和数字人的独立网页入口。"
            ),
        }
        self.owners = {
            service: name
            for name, entry in self.features.items()
            for service in entry.plugin.provides
        }
        await self.kernel.load(environment)
        choice = self.plan.selection
        for name, entry in CATALOG.items():
            implementation = choice.selected(name)
            self.loaded[name] = implementation
            try:
                await self.kernel.load(
                    entry.resolve(implementation), enabled=name not in choice.disabled
                )
            except ExceptionGroup as errors:
                if not recover:
                    if len(errors.exceptions) == 1:
                        raise errors.exceptions[0] from None
                    raise
                self._record_failure(name)
        await self.kernel.load(gateway)
        self._inspect_settings()

    def settings_policies(self):
        return {
            key: policy
            for name, feature in CATALOG.items()
            for key, policy in getattr(
                feature.resolve(self.loaded.get(name, "default")), "settings_policies", {}
            ).items()
        }

    def _record_failure(self, name):
        # Never interpolate exception messages, paths, remote endpoints or settings values.
        logging.getLogger(__name__).warning("plugin_lifecycle_failed %s", name)

    def _inspect_settings(self):
        status = self.kernel.status("configuration")
        self.repairable = (
            SettingsRepair.inspect(self.data)
            if status.state is State.FAILED and not status.blocked
            else None
        )

    def _describe(self):
        choice = self.plan.selection
        items = {}
        for name, entry in self.features.items():
            status = self.kernel.status(name)
            providers = [self.owners[key] for key in entry.plugin.requires]
            items[name] = dict(
                id=name,
                title=entry.title,
                group=entry.group,
                description=entry.description,
                enabled=name not in choice.disabled,
                protected=name not in CATALOG,
                state=status.state.value,
                error=status.error,
                blocked=status.blocked,
                dependencies=list(dict.fromkeys(providers)),
                dependents=[],
                missing=list(dict.fromkeys(self.owners[key] for key in status.missing)),
                provides=[key.__name__ for key in entry.plugin.provides],
                implementation=choice.selected(name),
                choices=entry.choices(),
            )
        for name, item in items.items():
            for provider in item["dependencies"]:
                items[provider]["dependents"].append(name)
        for item in items.values():
            affected = []
            pending = list(item["dependents"])
            while pending:
                key = pending.pop(0)
                if key in affected or items[key]["state"] != "active":
                    continue
                affected.append(key)
                pending.extend(items[key]["dependents"])
            item["affected"] = affected
        return dict(
            revision=self.revision,
            items=list(items.values()),
            issue=self.plan.issue,
            repair={"sections": self.repairable.sections} if self.repairable else None,
        )

    async def snapshot(self):
        async with self.lock:
            return self._describe()

    def _check(self, revision):
        if self.revision != revision:
            raise Conflict("插件状态已由其他窗口更改，请核对后再操作")

    async def _apply(self, name):
        choice = self.plan.selection
        enabled = name not in choice.disabled
        key = choice.selected(name)
        try:
            if self.loaded[name] != key:
                await self.kernel.unload(name)
                self.loaded[name] = key
                await self.kernel.load(CATALOG[name].resolve(key), enabled=enabled)
            elif enabled:
                await self.kernel.enable(name)
            else:
                await self.kernel.disable(name)
        except ExceptionGroup:
            # Desired state is already durable. Actual failures remain visible and retryable
            # unless the kernel could not confirm cleanup of the previous activation.
            self._record_failure(name)

    async def _commit(self, names):
        async def reconcile():
            try:
                with self.service_changes():
                    for name in names:
                        await self._apply(name)
            finally:
                self._inspect_settings()
                self.revision = uuid4().hex

        # Once the file is committed a disconnected browser must not interrupt the handoff.
        task = asyncio.create_task(reconcile())
        cancelled = None
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError as exc:
                cancelled = exc
        task.result()
        if cancelled:
            raise cancelled
        return self._describe()

    async def change(self, name, *, revision, enabled, implementation=None):
        async with self.lock:
            self._check(revision)
            if name not in self.features:
                raise KeyError(name)
            if name not in CATALOG:
                raise Protected
            status = self.kernel.status(name)
            if status.blocked:
                if status.state is not State.FAILED:
                    raise Conflict("相关插件正在清理，请等待退场完成")
                raise Conflict("旧实例未确认退出，请检查外部状态并重启工作台")
            choice = self.plan.selection.update(name, enabled, implementation)
            self.plan.save(choice)
            return await self._commit([name])

    async def repair(self, target, *, revision):
        async with self.lock:
            self._check(revision)
            if target == "restore" and self.plan.issue:
                self.plan.save(Selection(), restore=True)
                return await self._commit(CATALOG)
            if target == "repair-settings" and self.repairable:
                self.repairable.apply()
                return await self._commit(["configuration"])
            raise Conflict("当前没有可修复的配置")
