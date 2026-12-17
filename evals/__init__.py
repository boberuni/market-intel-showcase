"""Agent evaluation for the Market Intel MCP server.

This package sits outside ``src/marketintel`` on purpose: the product never calls an AI service,
and the evaluation harness, which does, can therefore never be imported by it. See README.md.
"""
