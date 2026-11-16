"""Case overview: open counts and the next action, taken from the pipeline's router."""

from fastapi import APIRouter, Request

from .pipeline import case_summary, next_work

router = APIRouter(prefix='/api/cases/{case_id}')


@router.get('/overview')
def overview(request: Request, case_id: str):
    with request.app.state.store.connection() as conn:
        conn.execute('BEGIN')
        result = case_summary(conn, case_id)
    result['next_work'] = next_work(result)
    return result
