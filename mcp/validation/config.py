from delivery import WorkingAgent
from exchange import Contract, Level, WorkRequest


class ValidationGrant(Contract):
    request: WorkRequest


class NativeValidator(WorkingAgent):
    validationGrant: ValidationGrant
    level: Level
