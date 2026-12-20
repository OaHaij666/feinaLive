from pydantic import Field, model_validator

from feina.config import Record


class Profile(Record):
    name: str = Field(default="飞娜", min_length=1, max_length=32)
    prompt: str = Field(
        default="你是飞娜，一位喜欢游戏的虚拟主播。用简短、自然的中文回应观众。", max_length=6000
    )


class Widget(Record):
    kind: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,31}$")
    x: float = Field(ge=0, le=1)
    y: float = Field(ge=0, le=1)
    scale: float = Field(default=1, ge=0.5, le=1.45)


class Layout(Record):
    # None selects the web application's preset. An empty list explicitly hides all widgets.
    items: list[Widget] | None = Field(default=None, max_length=64)
    theme: str = Field(default="sky", pattern=r"^[a-z][a-z0-9_-]{0,31}$")

    @model_validator(mode="after")
    def unique(self):
        if self.items is not None and len({w.kind for w in self.items}) != len(self.items):
            raise ValueError("请勿重复添加组件")
        return self
