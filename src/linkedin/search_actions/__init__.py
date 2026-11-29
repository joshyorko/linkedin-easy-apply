# Search Actions - LinkedIn Job Search
__all__ = ['search_linkedin_easy_apply']


def __getattr__(name):
    if name == 'search_linkedin_easy_apply':
        from .search import search_linkedin_easy_apply

        return search_linkedin_easy_apply
    raise AttributeError(f'module {__name__!r} has no attribute {name!r}')
