"""Redesigned memory architecture (see the "Amazon Agent Memory Redesign" doc).

task filter agent (filter_agent) -> one of four planners (planners) -> plan -> decision agent (agent, tracker)
-> judge -> memory written by code (learn), failure reflections by the reflection agent (reflect).
Stores: Successful/Failed Task DB (stores), Website DB = the existing site map.
"""
