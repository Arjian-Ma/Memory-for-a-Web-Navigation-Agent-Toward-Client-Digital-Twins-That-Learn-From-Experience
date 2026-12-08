"""Site map memory: what each Amazon page is about and where each click leads.

  python -m browser_agent.sitemap harvest          # edges from recorded runs (no browsing)
  python -m browser_agent.sitemap explore          # safe exploration from hub pages
  python -m browser_agent.sitemap summarize        # one model summary per page
  python -m browser_agent.sitemap stats | plan "goal" | export

Stored in site_map/site_map.sqlite3, outside action_memory/ so experiments do not move it.
It is website knowledge: only memory-on runs use it.
"""
