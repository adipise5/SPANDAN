"""LangGraph orchestration for the read-only part of legal impact review."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime


class ImpactState(TypedDict, total=False):
    analysis: dict
    changes: list[dict]


@dataclass(frozen=True)
class ImpactContext:
    analyze: Callable[[], dict]
    compare: Callable[[dict], list[dict]]


def analyze_evidence(state: ImpactState, runtime: Runtime[ImpactContext]):
    return {'analysis': runtime.context.analyze()}


def compare_baseline(state: ImpactState, runtime: Runtime[ImpactContext]):
    return {'changes': runtime.context.compare(state['analysis'])}


builder = StateGraph(ImpactState, context_schema=ImpactContext)
builder.add_node('analyze_evidence', analyze_evidence)
builder.add_node('compare_baseline', compare_baseline)
builder.add_edge(START, 'analyze_evidence')
builder.add_edge('analyze_evidence', 'compare_baseline')
builder.add_edge('compare_baseline', END)
workflow = builder.compile()


def assess(analyze, compare):
    result = workflow.invoke({}, context=ImpactContext(analyze, compare))
    return result['analysis'], result['changes']
