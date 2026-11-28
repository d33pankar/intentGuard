"""Writes of the experiments slice (ADR-0028): the registry's rules, recording runs
under them, running a config (an `eval` config, or a `calibrate` one, ADR-0031), and
exporting and importing runs. Each concern is a
module of this package; the names callers use are re-exported here."""

from intentguard.experiments.services.calibrate import run_calibration
from intentguard.experiments.services.execute import (
    DirtyTreeError,
    Outcome,
    ReadData,
    expectation_mismatches,
    resolve_data,
    run_config,
)
from intentguard.experiments.services.reproduction import (
    Reproduction,
    ReproductionRefusedError,
    configs_to_repeat,
    reproduce,
)
from intentguard.experiments.services.rules import (
    FinalRunExistsError,
    Keys,
    RunFacts,
    RunRefusedError,
    ScorerIdentity,
    SelectionMissingError,
    SplitGuardError,
    check_rules,
    run_keys,
    same_rows,
)
from intentguard.experiments.services.runs import (
    DataUsed,
    NewRun,
    export_path,
    insert_run,
    record_run,
)
from intentguard.experiments.services.transfer import (
    Imported,
    export_of,
    fit_record,
    import_run,
    run_record,
    write_export,
)

__all__ = [
    "DataUsed",
    "DirtyTreeError",
    "FinalRunExistsError",
    "Imported",
    "Keys",
    "NewRun",
    "Outcome",
    "ReadData",
    "Reproduction",
    "ReproductionRefusedError",
    "RunFacts",
    "RunRefusedError",
    "ScorerIdentity",
    "SelectionMissingError",
    "SplitGuardError",
    "check_rules",
    "configs_to_repeat",
    "expectation_mismatches",
    "export_of",
    "export_path",
    "fit_record",
    "import_run",
    "insert_run",
    "record_run",
    "reproduce",
    "resolve_data",
    "run_calibration",
    "run_config",
    "run_keys",
    "run_record",
    "same_rows",
    "write_export",
]
