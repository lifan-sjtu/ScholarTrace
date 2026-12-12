"""数据契约基类与通用字段类型。"""

from typing import Annotated

from pydantic import BaseModel, ConfigDict, StringConstraints

# 非空字符串：落盘前去除首尾空白；空串一律视为缺失。
NonEmptyStr = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class SchemaBase(BaseModel):
    """所有契约实体的基类。

    - extra="forbid"：契约外字段直接报错，防止随手加字段导致口径漂移；
    - populate_by_name：允许用 Python 字段名或别名构造；
    - str_strip_whitespace：统一去除文本首尾空白。
    """

    model_config = ConfigDict(
        extra="forbid",
        populate_by_name=True,
        str_strip_whitespace=True,
    )
