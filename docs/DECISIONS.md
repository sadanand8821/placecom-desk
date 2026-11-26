# Decisions

## Agreed
- Role titles: a domain after the title is a strict filter ("Program Manager, Public Health"
  only matches postings mentioning public health). A title without one is broad. Domain words
  still raise scores through the 25-point domain component. What you write is what you get.
- Titles that reduce to generic words ("Manager", "Director") are never searched.
- Hiring counts use exact-phrase title matching; listings are checked for the real phrase
  before storing. Pool membership is decided from the title, not the stored label.
- Hiring changes are compared only from 2026-11-26 (when exact matching began).
- Run modes: mock (fake clients, mock database copy), cheap (20b model, no web search,
  tight caps), full. Every run has hard caps on calls, tokens, credits and steps.
- gpt-oss models run at temperature 1 with low reasoning effort; Groq JSON mode is off.
- No LinkedIn automation or scraping. One account per provider; no multiple accounts.
- Discovery adds only companies with 1,000+ employees (may need lowering for hospitals).

## Pending
- Step 5e: carry domains into hiring counts, listings and discovery. Waiting for both
  students to settle their titles.
- Prafful: drop zero-demand titles; choose from Medical Superintendent, Medical Affairs
  Manager, Product Manager, Digital Health, Program Manager, Health Education.
- Sadanand: rename to plain "Product Manager" / "Product Owner" where breadth is wanted.

## Domain modes (agreed 26 Nov)
- Each title's domain is "required" (strict filter) or "preferred" (scoring only),
  decided from the profile: descriptive qualifiers (mobile, B2B) are preferred; an
  industry qualifier is required if that industry is in the student's background,
  preferred otherwise. A student or placecom member can override any title.
