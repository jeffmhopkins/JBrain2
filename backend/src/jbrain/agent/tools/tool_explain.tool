---
name: tool_explain
version: 1
permission: read
params:
  type: object
  properties:
    name:
      type: string
      description: The tool name, exactly as listed.
  required: [name]
---
Read the full use-guide for one tool: what it does, when to reach for it, its parameters with
an example, and its pitfalls. Most tools in your list show a one-line summary and their exact
parameters; call this when the summary is not enough to be sure a tool is the right one or to
fill its arguments correctly. It reads a guide only: it never runs the tool.
