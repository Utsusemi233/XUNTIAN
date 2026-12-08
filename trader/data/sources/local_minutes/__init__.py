from .adapter import read_window
from .execution import read_execution_window, candidate_windows, proposal_windows
from .baostock_view import read_baostock_window
from .restoration_view import read_bounded_restoration
from .forecast_paths import read_forecast_path
from .training_coverage import read_training_window


def update_forecast_followups(**kwargs):
    from .daily_followups import update_forecast_followups as update
    return update(**kwargs)


def read_forecast_followup(candidate_id,**kwargs):
    from .daily_followups import read_forecast_followup as read
    return read(candidate_id,**kwargs)

def read_scoring_window(*args, **kwargs):
    from .scoring_view import read_scoring_window as read
    return read(*args, **kwargs)


__all__ = ['read_window', 'read_execution_window', 'candidate_windows', 'proposal_windows', 'read_baostock_window', 'read_bounded_restoration', 'read_forecast_path', 'update_forecast_followups', 'read_forecast_followup', 'read_scoring_window', 'read_training_window']
