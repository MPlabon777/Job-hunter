"""Starter watchlist: companies believed to publish jobs on Greenhouse or Lever boards.

Tokens are unverified until the first successful read; a 404 marks a board invalid and it
is skipped afterwards. Users edit their own watchlist through the API.
"""

SEED_COMPANIES: list[tuple[str, str, str]] = [
    # (company name, ats_type, board token)
    ("Stripe", "greenhouse", "stripe"),
    ("Airbnb", "greenhouse", "airbnb"),
    ("Coinbase", "greenhouse", "coinbase"),
    ("Robinhood", "greenhouse", "robinhood"),
    ("Datadog", "greenhouse", "datadog"),
    ("Cloudflare", "greenhouse", "cloudflare"),
    ("GitLab", "greenhouse", "gitlab"),
    ("Figma", "greenhouse", "figma"),
    ("Brex", "greenhouse", "brex"),
    ("Chime", "greenhouse", "chime"),
    ("Affirm", "greenhouse", "affirm"),
    ("Dropbox", "greenhouse", "dropbox"),
    ("Pinterest", "greenhouse", "pinterest"),
    ("Reddit", "greenhouse", "reddit"),
    ("Instacart", "greenhouse", "instacart"),
    ("Lyft", "greenhouse", "lyft"),
    ("Twilio", "greenhouse", "twilio"),
    ("Okta", "greenhouse", "okta"),
    ("Asana", "greenhouse", "asana"),
    ("Discord", "greenhouse", "discord"),
    ("Duolingo", "greenhouse", "duolingo"),
    ("Gusto", "greenhouse", "gusto"),
    ("MongoDB", "greenhouse", "mongodb"),
    ("Elastic", "greenhouse", "elastic"),
    ("Samsara", "greenhouse", "samsara"),
    ("Toast", "greenhouse", "toast"),
    ("Carta", "greenhouse", "carta"),
    ("Marqeta", "greenhouse", "marqeta"),
    ("SoFi", "greenhouse", "sofi"),
    ("Mercury", "greenhouse", "mercury"),
    ("Netflix", "lever", "netflix"),
    ("Palantir", "lever", "palantir"),
    ("Plaid", "lever", "plaid"),
    ("Spotify", "lever", "spotify"),
    ("Kraken", "lever", "kraken"),
    ("Zoox", "lever", "zoox"),
    ("Mistral AI", "lever", "mistral"),
    ("Outreach", "lever", "outreach"),
    ("Highspot", "lever", "highspot"),
    ("Dun & Bradstreet", "lever", "dnb"),
]
