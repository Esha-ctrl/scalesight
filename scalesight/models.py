"""Data passed between pipeline stages."""

from typing import Literal

from pydantic import BaseModel


class CodeRef(BaseModel):
    file: str  # relative to the app root, forward slashes
    start_line: int
    end_line: int


class QueryCall(BaseModel):
    library: Literal["prisma", "drizzle", "pg"]
    model: str | None  # Table.model it targets; None for raw SQL
    operation: str  # e.g. "findMany", "select", "insert"
    args: list[str]  # Prisma: keys of the first argument; Drizzle: chained methods, e.g. ["where", "limit"]
    sql: str | None = None  # literal SQL text, when the query is raw SQL
    code_ref: CodeRef


class Endpoint(BaseModel):
    method: str  # "ANY" when the handler does not branch on the method
    path: str  # dynamic segments as {id}, catch-all as {slug*}
    handler: CodeRef
    queries: list[QueryCall]


class Column(BaseModel):
    field: str  # name in the ORM schema
    name: str  # name in the database
    type: str
    nullable: bool


class Index(BaseModel):
    columns: list[str]
    unique: bool


class ForeignKey(BaseModel):
    columns: list[str]
    references_table: str
    references_columns: list[str]


class Table(BaseModel):
    name: str
    model: str  # name the code uses: Prisma model, Drizzle table variable, or the SQL table name
    columns: list[Column]
    primary_key: list[str]
    indexes: list[Index]
    foreign_keys: list[ForeignKey]


class Schema(BaseModel):
    tables: list[Table]


class Stack(BaseModel):
    frameworks: list[str]
    data_access: list[str]
    unsupported: list[str]  # parts of the app v1 does not check, shown in the report
    supported: bool


class AppMap(BaseModel):
    stack: Stack
    endpoints: list[Endpoint]
    database: Schema
