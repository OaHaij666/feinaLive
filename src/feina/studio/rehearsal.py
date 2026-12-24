"""Request-scoped model rehearsal. No retained session or tool execution."""

from feina.text import Function, Message, Request


def prepare(profile, prompt, history, names, registry, **options):
    available = {t["name"]: t for t in registry.describe()} if names else {}
    tools = []
    for name in names:
        if name not in available:
            raise ValueError("所选工具已离线，请刷新工具列表")
        item = available[name]
        tools.append(Function(name, item["description"], item["schema"]))
    return Request(
        (*history, Message(role="user", text=prompt)),
        f"主播名：{profile.name}\n{profile.prompt}",
        tuple(tools),
        **options,
    )
