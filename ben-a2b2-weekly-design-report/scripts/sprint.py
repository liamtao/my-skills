import re
from datetime import date, timedelta

def sprint(cycle):
    name = re.match(r'(?i)^(?:sprint|s)\s*(\d+)\b', cycle['title'])
    start = date.fromisoformat(cycle['startsAt'][:10])
    stop = date.fromisoformat(cycle['endsAt'][:10])
    if not name or start.weekday() != 2 or stop-start != timedelta(days=7):
        raise ValueError('Check Linear sprint name and Wednesday boundaries')
    return (f'A2B2 Design Weekly Report · sprint {name[1]}',
            f'{start} – {stop-timedelta(days=1)}')
