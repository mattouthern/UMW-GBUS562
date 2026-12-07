# UMW-GBUS562
GBUS 562 Coursework

## About

This repository holds coursework and materials created for GBUS 562: AI Language Models at the University of Mary Washington (UMW). Content is organized into weekly folders, one for each week of the course.

## Weekly Material

1. [week-01](week-01/)
2. [week-02](week-02/)
3. [Week 3](week-03/): a RAG tool that answers questions from Copperline Manufacturing's finance documents, built with Claude Code.
4. [Week 4](week-04/): an AI agent that prepares replies to HR emails using tools from an MCP server, built with Claude Code. It works for any organization folder (Hartwell Foods, Ridgeline Hotels).
5. [Week 5](week-05/): a team of AI agents that prepares a company's response to supplier emails, built with Claude Code. It works for any company folder (Brookfield Bikes, Copperline Coffee Machines).
6. [Week 6](week-06/): a service desk assistant for Alder Creek Heating & Cooling that sorts a customer's service request by priority and drafts a JSON reply with Claude.
   - An evaluation of the capstone DHS forecast assistant: [test cases](week-06/test-cases.csv), an [evaluation program](week-06/evaluate_dhs.py) that runs each case through the assistant and checks every reply in code, [saved runs](week-06/runs/), the [prompts](week-06/prompts.md) used, and a [write-up](week-06/writeup.md) of the results.
7. [Week 7](week-07/): an order reader for Ridgeway Restaurant Supply that sends a customer's emailed order to Claude and returns the order lines as JSON, with token counts and timing.

## Capstone

[Capstone](capstone/): a DHS forecast assistant that tracks changes in the Department of Homeland Security's contract opportunity forecast and uses Claude to find opportunities that fit a company's capabilities, with an MCP server that also works in Claude Code. An output guardrail in code checks that every APFS Number in Claude's answer exists in the forecast database before the user sees it. See the [proposal](capstone/proposal.md).
