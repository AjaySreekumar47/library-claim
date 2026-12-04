"""One stored-state count contract for UI, tool results and spoken answers."""
import re


def is_count_request(text):
    text=text.casefold()
    return bool(re.search(r'\b(?:active|book|inventory|claim)\s+count\b',text)
                or re.search(r'\bwhat\b.*\bactive books\b',text)
                or re.search(r'\bhow many\b.*\b(?:books|items|records)\b',text))


def inventory_summary(state):
    packet=state['packet']
    active=packet['totals']['book_count']
    excluded=sum(b.get('excluded',False) for b in packet['books'])
    unresolved=len({s['record_id'] for s in packet['observation_sources']
                    if s['note'].startswith('Frame analysis candidate') and s['association']!='associated'})
    pending=sum(not s['resolved_record_id'] for s in packet.get('unresolved_observations',[]))
    text=f'The saved inventory has {active} active book records and {excluded} excluded book records. The count is provisional.'
    if unresolved:text+=' Repeat views still need review.'
    if pending:text+=f' There are {pending} unresolved sightings, not included in that count.'
    return {'revision':state['revision'],'active_books':active,'excluded_books':excluded,
            'unresolved_records':unresolved,'unresolved_sightings':pending,'provisional':True,'text':text}
