from typing import TypedDict

class State(TypedDict):
    project_id : str
    project_root : str
    requirement : str
    
    plan : dict
    database_required : bool
    database_schema : dict
    
    files : list[str]
    
    testing_output : str
    testing_passed : bool
    testing_result : dict
    
    errors : list[str]
    
    debug_attempts: int
    coding_execution: dict
    debugging_execution: dict

    decision: str
    confidence: float
    status: str


