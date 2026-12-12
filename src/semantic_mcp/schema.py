"""生成试点 PostgreSQL 部署草案，包括业务语义表与 MCP 留痕表。"""

from sqlalchemy import JSON, Column, DateTime, MetaData, String, Table
from sqlalchemy.dialects import postgresql

from revmoment_ontology.schema import metadata as business_tables

metadata = MetaData()
for table in business_tables.sorted_tables:
    table.to_metadata(metadata)

tool_call_log = Table(
    "tool_call_log", metadata,
    Column("call_id", String(36), primary_key=True),
    Column("decision_id", String(64), nullable=True, index=True),
    Column("tool", String(64), nullable=False),
    Column("arguments", JSON, nullable=False),
    Column("result", JSON, nullable=False),
    Column("ontology_version", String(32), nullable=False),
    Column("called_at", DateTime, nullable=False),
    comment="工具调用记录，下一迭代接入",
)


if __name__ == "__main__":
    from sqlalchemy.schema import CreateIndex, CreateSchema, CreateTable, SetColumnComment, SetTableComment

    dialect = postgresql.dialect()
    namespace = "revmoment_semantic"
    print(str(CreateSchema(namespace, if_not_exists=True).compile(dialect=dialect)) + ";")
    ddl_metadata = MetaData()
    for table in metadata.sorted_tables:
        table = table.to_metadata(ddl_metadata, schema=namespace)
        statements = [CreateTable(table)]
        statements.extend(CreateIndex(index) for index in sorted(table.indexes, key=lambda i: i.name))
        if table.comment:
            statements.append(SetTableComment(table))
        statements.extend(SetColumnComment(column) for column in table.columns if column.comment)
        for statement in statements:
            print(str(statement.compile(dialect=dialect)).strip() + ";")
        print()
