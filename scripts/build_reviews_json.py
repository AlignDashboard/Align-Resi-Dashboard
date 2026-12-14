"""Write docs/reviews.json: The Landing's Google reviews, coded by hand.

The Landing tab's "Google reviews" view draws this file. There is no feed behind
it: Google answers the pipeline's network with its "unusual traffic" page, so the
reviews arrive as the Google Maps list copied by hand and pasted in. This script
is where that copy is coded -- one row per review, with its tone, the themes it
raises and whether the owner replied -- and docs/reviews.json is written from it.
Never edit the JSON by hand.

    python scripts/build_reviews_json.py

What the copy cannot carry, and the rows therefore do not claim:
  - Star ratings. Google draws them as an icon and copied text leaves it out,
    so tone is read from each review's visible text. No rating is published.
  - Dates. Google shows "3 months ago" or "4 years ago", so months_ago is read
    from that and a month is approximate. "a year ago" covers anything 12 to 23
    months old, and "2 years ago" anything 24 to 35.
  - The rest of a long review. Google cuts it at a "More" link; those rows are
    text "cut off" and coded from what was visible. Where the owner's reply
    names what the hidden text raised, the theme is taken from the reply and
    the row's note says so.

Reviewer names are never recorded, and unit numbers are taken out of excerpts.
A staff member a review praises by name keeps the name; one a review criticizes
by name is replaced with their role.

A review keeps its number from copy to copy. A new one takes the next number,
and one Google no longer lists leaves its number unused, so a finding that
cites "review 26" means the same review after every refresh. New numbers are
given newest first. The page lists the rows newest first by months_ago,
whatever order the copy was in: Google sorts by relevance unless asked for
newest first, and the 14 Dec 2026 copy was sorted by relevance.

To refresh from a new copy: set COPIED, recode the rows against the paste
(Google's relative dates move, edits re-date a review, replies appear), give
new reviews the next numbers, and run this. A review the last copy had and
this one does not is either listed in CARRIED -- kept as last coded, with its
age moved on to this copy's date -- or gone. Each run stores its copy under
data/the-landing/reviews/<copied>.json, and the next copy is compared against
the newest one stored before it: what is new, seen for the first time, edited,
gone, newly answered or recoded is published as `changes`, with the earlier
copy's rows as `previous`, so the page can say what moved without a typed count.

The page computes every count from the rows, so recoding a row here is the
whole refresh. The tallies asserted at the bottom are the ones made by hand for
the current copy; change them deliberately when the rows change.
"""
import datetime
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "reviews.json"
SNAPSHOTS = ROOT / "data" / "the-landing" / "reviews"
COPIED = datetime.date(2026, 12, 14)

# In the last copy but not this one: nine star ratings with no text and three
# reviews with text (14, 29, 38). They are taken from the copy they were last
# seen in, as coded then, with only their age moved on -- build() does that, so
# they are not retyped below. A review the last copy had that is neither here
# nor in REVIEWS is reported as gone.
CARRIED = {1, 2, 5, 7, 14, 29, 37, 38, 40, 44, 53, 56}

# Order is the order the page lists them in; counts decide nothing about it.
THEMES = [
    ("P1", "problem", "Slow or no response",
     "Management does not answer emails, calls or office visits, or reaches out only after a bad review.",
     "Emails, calls and office visits go unanswered: a renewal after five emails (6), a deposit (17), the final "
     "lease a week before move-in (3), mail forwarding (12), routine email (18). Review 14 says the website, email "
     "and phone are run by AI, and reviews 3 and 6 say management reached out only after a bad review. The newest "
     "reviews say this has changed (60, 62). Years earlier, prospects could not book a tour or get an answer "
     "(70, 92)."),
    ("P3", "problem", "Fees, price & value",
     "Charges outside the lease, package or utility charges, rent seen as poor value, management called greedy "
     "or money-first.",
     "Charges outside the lease until challenged (4), package-locker charges for residents who are away (12), "
     "rent called “highway robbery” (12) and poor value (10, 18) at $6.5K a month for a two-bed (18). "
     "Management is called greedy or money-first (3, 4, 15, 26). Billing complaints go back years: water alone "
     "billed at $80 to $175 in some months (47), monthly discrepancies (88) and violation fees with no "
     "violation (86)."),
    ("P4", "problem", "Staff conduct",
     "Staff described as rude, condescending, disorganized, unprofessional or incompetent; staff turnover.",
     "Staff described as rude, condescending, disorganized or unprofessional (3, 8, 15, 17, 20) or incompetent "
     "(3, 4, 55). Review 8 names a staff member as rude, and the owner's reply to review 14 answers concerns about "
     "interactions with the team. Reviews 22 and 24 point to staff turnover. Older reviews describe a leasing agent "
     "one visitor called the rudest they had ever met (85) and a lease that took over a month to sign (67)."),
    ("P5", "problem", "Building & amenities",
     "The gym, common areas, social events, alarms, the building's design or a fading community.",
     "A small, busy gym (10, 25), common areas less well kept and the monthly social events dropped (4), alarms "
     "sounding all day (11), the elevators and BBQ grills, according to the owner's reply (6), and a long-time "
     "resident who “saw the life of it get drained away” (12). Review 24 blames the building's design. "
     "Older reviews raise noise and smells (72, 106) and cheap finishes (105)."),
    ("P2", "problem", "Deposits & move-out",
     "Deposits returned late or not at all, move-out charges such as cleaning or paint, a hard move-out, slow "
     "refunds.",
     "A refund of nearly $6,000 still unpaid after a January move-out (54, 55), a deposit check months late (17), "
     "a difficult move-out (20), a deposit account the owner's reply says was reopened (26) and a final bill "
     "another reply offers to review (25). The complaint goes back years: deposits returned late, clawed back "
     "or not at all (31, 33, 66, 86, 99)."),
    ("P6", "problem", "Packages & mail",
     "Package lockers and their fees, lost mail, mail forwarding.",
     "A mail room that loses mail, package lockers that charge residents who are away, and no mail forwarded "
     "after move-out (12)."),
    ("H1", "highlight", "Helpful staff",
     "Praise for leasing, management, resident services or maintenance staff, by name or in general.",
     "The newest reviews praise the team for communication and real answers (60, 62), and two credit a change "
     "in management (59, 62). Tours are praised again and again (16, 58, 61). Lina is named in reviews 19, 21 "
     "and 22, Marissa in 61 and Edwin in 62, and years earlier reviewers named leasing agents the same way "
     "(63, 65, 77, 96)."),
    ("H2", "highlight", "Apartments & building",
     "The units, finishes, light, views, appliances, the building itself or its location.",
     "Light-filled units with East Bay views and modern finishes (27), good appliances in a newer building (25), "
     "a building and units still well maintained after years (57), a property that has felt well taken care of "
     "since the change in management (59) and “very good apartments” (13). Even critical reviews call "
     "the building nice (6, 20), and older ones praise the views, ceilings and appliances (42) and the "
     "interiors (109)."),
    ("H3", "highlight", "Amenities & community",
     "Common areas, the gym, the conference room, package service, the community feel.",
     "The conference room by the gym (9), the amenities in general (13), the well-maintained amenities (60) and, "
     "according to the owner's reply, the resident events and holiday decorations (59). The owner's replies "
     "thank older reviews for praising the café and co-working space (39, 45), and reviews from years ago "
     "praise the community events (74, 76)."),
]

# (review number, shown on Google, months ago, edited, text, tone, former
#  resident, about leasing, staff praised by name, themes, owner reply, excerpt,
#  note) -- newest first. The carried reviews are added by build().
REVIEWS = [
    (59, "2 weeks ago", 0, False, "cut off", "Positive", False, False, None, ["H1", "H2", "H3"], "Yes",
     "Since the management change mid 2026, this property has felt very well taken care of. The team is kind and "
     "welcoming but also reinforces expectations of the lease agreement to ensure all residents have a great "
     "experience and enjoy the place…",
     "Current resident, staying another year according to the owner's reply, which also thanks it for noticing the "
     "maintenance, community upkeep, resident events and holiday decorations the copy cuts off, so the community "
     "theme is taken from it"),
    (60, "2 weeks ago", 0, False, "full", "Positive", False, False, None, ["H1", "H3"], "Yes",
     "The Landing has been an exceptional living experience. The responsive and approachable management, friendly "
     "staff, and well-maintained amenities make the building warm and inviting. We have loved living at the "
     "Landing and can’t recommend it enough.",
     "Current resident"),
    (61, "3 weeks ago", 0, False, "full", "Positive", False, True, "Marissa", ["H1"], "Yes",
     "Marissa came in on a Saturday to show us the property, and going that extra mile was very appreciated. She "
     "was attentive, engaged and articulate. Clearly The Landing has good management!",
     "Visitor on a tour. The owner's replies to 6 and 18 name Marissa as the property manager"),
    (62, "a month ago", 1, False, "cut off", "Positive", False, False, "Edwin", ["H1"], "Yes",
     "Nearly a year at The Landing- love it here and it keeps getting better. New leadership has changed the "
     "place, starting with communication: you know what’s going on, and when you reach out you get a real "
     "response. Huge shout-out to Edwin,…",
     "Current resident of nearly a year"),
    (54, "2 months ago", 2, False, "cut off", "Negative", True, False, None, ["P2"], "Yes",
     "The Landing has made getting our security deposit back an absolute nightmare. We moved out in January 2026. "
     "It is October, and the nearly $6,000 refund they calculated is still unpaid, even though our lease says the "
     "refund was due within 21…",
     "Moved out in January 2026; the owner's reply says the account and the earlier refund checks are being reviewed"),
    (55, "2 months ago", 2, False, "cut off", "Negative", True, False, None, ["P2", "P4"], "Yes",
     "Literally never live here. To be more specific, they will steal your deposit and never give it back. Do not "
     "live at The Landing if you expect competent management or to get your…",
     "Same household as review 54, per the owner's replies, which mention refund checks that could not be deposited"),
    (57, "2 months ago", 2, False, "cut off", "Positive", True, False, None, ["H2"], "Yes",
     "Lived there since 2020 and lived across 3 different units and really loved my time there. The property is "
     "beautiful and the building and units are very well maintained even after all these years. It's very dog "
     "friendly and the staff is very…",
     "Lived there from 2020, across three units; cut off as it turns to the staff"),
    (22, "Edited 2 months ago", 2, True, "cut off", "Mixed", False, False, "Lina", ["P4", "H1"], "Before edit",
     "Updating my review: While Lina is an awesome member of the team. This place has gone through 3…",
     "Rewritten since Sep 30, when it praised the leasing team; cut off after “gone through 3”, coded as turnover. "
     "Its reply answers the earlier version, in the words of the reply to review 21"),
    (58, "2 months ago", 2, False, "full", "Positive", False, True, None, ["H1"], "Yes",
     "Had a tour & was very impressed ! The community manager was super helpful. She was extremely knowledgable on "
     "the property and amenities. 10/10!",
     "Visitor on a tour"),
    (11, "Edited 2 months ago", 2, True, "cut off", "Negative", False, False, None, ["P5"], "Before edit",
     "Their alarms have been blasting all day. This is probably annoying 10,000 people in the area.",
     "Edited again since Sep 30. The owner's reply, from a year ago, says no lease record was found for the reviewer"),
    (3, "3 months ago", 3, False, "full", "Negative", True, True, None, ["P1", "P3", "P4"], "Yes",
     "Greedy, incompetent, and condescending… when I was moving in I emailed, called, and had someone look for [the "
     "property manager] in her office but got no response… after leaving a negative review I get contacted by [the "
     "property manager] and not when I needed help",
     "Staff name replaced with role. This copy cuts it off at “More”; the excerpt is the full text the Oct 19 copy "
     "showed"),
    (4, "3 months ago", 3, False, "full", "Negative", True, False, None, ["P3", "P4", "P5"], "Yes",
     "the new management is incompetent and greedy. The common areas aren't well kept, they got rid of the monthly "
     "social activities and charge random fees that aren't a part of the lease agreement until you confront them",
     None),
    (6, "4 months ago", 4, False, "cut off", "Mixed", False, False, None, ["P1", "P5", "H2"], "Yes",
     "Quite a nice spot to live, I would rate higher but management has not responded to our 5 or so emails about "
     "lease renewal options / negotiation. It seems they respond to bad google reviews though!",
     "Current resident, since renewed. The owner's reply answers comments on the elevators, BBQ grills and common "
     "areas that the copy cuts off, so the building theme is taken from it"),
    (8, "4 months ago", 4, False, "full", "Negative", False, False, None, ["P4"], "Yes",
     "[staff member] is so rude and stingy",
     "Staff name replaced with role; unit number removed"),
    (9, "4 months ago", 4, False, "full", "Positive", False, False, None, ["H3"], "Yes",
     "theres a conference room by the gym. took all my meetings here",
     None),
    (10, "4 months ago", 4, False, "full", "Negative", False, False, None, ["P3", "P5"], "Yes",
     "Not worth it - super small gym and nothing worth the price",
     None),
    (12, "Edited 5 months ago", 5, True, "full", "Negative", True, False, None, ["P1", "P3", "P5", "P6"], "Before edit",
     "saw the life of it get drained away. They have a mail room that loses your mail, lockers for large packages "
     "that they charge you $ for… rent is absolute highway robbery (even for SF)… they haven't forwarded a single "
     "piece",
     "Owner's reply answers an earlier, positive version of the review. This copy cuts it off at “More”; the "
     "excerpt is the full text the Oct 19 copy showed"),
    (13, "5 months ago", 5, False, "full", "Positive", False, False, None, ["H2", "H3"], "Yes",
     "Very good apartments and ammenities",
     None),
    (15, "Edited 6 months ago", 6, True, "full", "Negative", False, False, None, ["P3", "P4"], "Yes",
     "Rude, unprofessional, and only concerned with making money.",
     None),
    (16, "6 months ago", 6, False, "full", "Positive", False, True, "Latiffia", ["H1"], "Yes",
     "The leasing manager was incredibly welcoming. I also got to meet Latiffia… she went above and beyond to help "
     "me and really made my day. Great team!",
     "Visitor on a tour"),
    (17, "7 months ago", 7, False, "cut off", "Negative", True, False, None, ["P1", "P2", "P4"], "Yes",
     "It's been 3 months since we've moved out and no sign of our deposit check. We have contacted building "
     "management repeatedly with zero response. Have never experienced unprofessionalism to this degree",
     None),
    (18, "9 months ago", 9, False, "full", "Negative", False, False, None, ["P1", "P3"], "Yes",
     "doesn't reply to emails. extremely poor customer service, especially when you consider rental for a 2 bedroom "
     "apartment is 6.5K per month.",
     None),
    (19, "9 months ago", 9, False, "full", "Positive", False, True, "Lina", ["H1"], "Yes",
     "Amazing time at The Landing, Lina in particular was incredibly helpful throughout the entire process.",
     None),
    (20, "9 months ago", 9, False, "full", "Mixed", True, False, None, ["P2", "P4", "H2"], "Yes",
     "The building is nice overall but management was not good - rude and disorganized… Move out process was also "
     "very difficult.",
     None),
    (21, "9 months ago", 9, False, "full", "Positive", False, False, "Lina", ["H1"], "Yes",
     "thank the resident service department for helping me locate a missing package… Thank you, Lina for your "
     "support.",
     None),
    (24, "Edited 10 months ago", 10, True, "cut off", "Mixed", False, False, None, ["P4", "P5"], "Before edit",
     "I truly believe it is the way property was built, there are only so many things a management company can do. "
     "The turnover of staff…",
     "Owner's reply is three years old"),
    (25, "11 months ago", 11, False, "cut off", "Mixed", True, False, None, ["P2", "P5", "H2"], "Yes",
     "Lived here for 3 years. Nice residence, pretty new building with nice appliances and finishes. The gym is on "
     "the smaller side and gets busy during peak hours",
     "The owner's reply answers notes on inspection scheduling and deposit accounting that the copy cuts off, and "
     "offers to review the final billing, so the deposit theme is taken from it"),
    (26, "11 months ago", 11, False, "cut off", "Negative", True, False, None, ["P1", "P2", "P3"], "Yes",
     "this building has extremely illegal, shady, predatory, and heartbreaking practices. That's what they spend "
     "all their time on instead of responding to residents' needs. They are extremely greedy.",
     "The owner's reply ties it to a lease buy-out clause and reopens the deposit accounting, so the deposit theme "
     "is taken from it"),
    (27, "a year ago", 12, False, "full", "Positive", False, True, "Lina", ["H1", "H2"], "Yes",
     "Beautiful light filled apartment with East Bay views. Lovely modern finishes. Loved the comprehensive "
     "tour—Lena was courteous and friendly",
     "Written 'Lena'; the owner's reply calls her Lina"),
    (28, "Edited a year ago", 12, True, "cut off", "Unclear", True, False, None, [], "No",
     "Writing a new review. I was a resident this last year (06/24-06/25). There was a change in management halfway "
     "through the year.",
     "Cut off before giving a view"),
    (30, "a year ago", 12, False, "cut off", "Negative", False, True, None, ["P1", "P2"], "Yes",
     "they require a $1000 security deposit for the application… after I cancelled the application, their return "
     "policy…",
     "Applicant; refund of an application deposit. The owner's reply says the team is not always at its desks and "
     "that the two spoke by phone in the end, so the response theme is taken from it"),
    (31, "a year ago", 12, False, "cut off", "Negative", True, False, None, ["P1", "P2", "P4"], "Yes",
     "I moved out in May 2025 and didn't receive any portion of my security deposit until this October, only after "
     "months of fighting this and being ignored. Management was shady, unresponsive, and unprofessional",
     None),
    (32, "a year ago", 12, False, "cut off", "Positive", False, True, "Lina", ["H1"], "No",
     "I am not a resident, and I've so far only had a chance to interact with the leasing agent Lina… Lina is super "
     "kind, caring, and diligent.",
     "Not a resident"),
    (33, "a year ago", 12, False, "full", "Negative", True, False, None, ["P2"], "No",
     "They don't return your security deposit and charge hefty cleaning fees and repainting fees even when you have "
     "hired a professional cleaner before leaving and never touched the walls",
     None),
    (34, "a year ago", 12, False, "cut off", "Mixed", False, False, None, ["P3", "H1", "H2"], "No",
     "Apartments are fairly nice and maintenance staff is responsive… priced and marketed like a luxury apartment "
     "community and that's definitely not the experience.",
     None),
    (35, "a year ago", 12, False, "cut off", "Unclear", False, False, None, [], "No",
     "Typical SF apartment rental experience. Positives:…",
     "Cut off before giving a view"),
    (36, "a year ago", 12, False, "cut off", "Negative", False, False, None, ["P4"], "Yes",
     "I don't even live in the building and I go to the coffee called Progeny… The way she approached us…",
     "Café visitor, not a resident"),
    (39, "Edited a year ago", 12, True, "cut off", "Positive", False, False, None, ["H1", "H3"], "Yes",
     "UPDATE - Ownership and tenant facing management has changed hands a few times since my review - updating "
     "comments to reflect current management. The current management at The Landing has taken the baton and run "
     "with the…",
     "The owner's reply thanks it for a shoutout to the team and the Progeny café, so the amenities theme is "
     "taken from it"),
    (41, "a year ago", 12, False, "cut off", "Positive", False, False, "Nicholas", ["H1", "H3"], "Yes",
     "Nicholas and the team are doing an amazing job with livening up the community here at The Landing.",
     None),
    (42, "a year ago", 12, False, "cut off", "Positive", False, False, "Vince, John and Will", ["H1", "H2"], "Yes",
     "Very happy with my experience here. Easily the nicest apartment I've lived in. Top of the line appliances, "
     "10+ ft ceilings, spectacular view.",
     "The owner's reply thanks it for shoutouts to the management, maintenance and front desk teams, naming Vince, "
     "John and Will, so the staff theme is taken from it"),
    (43, "a year ago", 12, False, "full", "Positive", False, False, None, ["H2", "H3"], "Yes",
     "Nice ambiance, close to dogpatch, clean.",
     None),
    (45, "a year ago", 12, False, "cut off", "Positive", False, False, None, ["H1", "H3"], "Yes",
     "I moved in right as the management changed and have had an incredible experience with the new management. "
     "They are extremely helpful, someone is always here even on weekends",
     "The owner's reply thanks it for praise of the new coffee shop, the gym and the co-working space, so the "
     "amenities theme is taken from it"),
    (46, "a year ago", 12, False, "cut off", "Negative", True, False, None, ["P1", "P2", "P3"], "Yes",
     "New management is not better than the old one. Poor communication during the management change. Move out "
     "experience is terrible… Wall paint charge is overpriced",
     "The owner's reply also answers a point on utility billing that the copy cuts off, so the fees theme is "
     "taken from it"),
    (47, "a year ago", 12, False, "cut off", "Mixed", False, False, None, ["P3", "P5", "H1", "H2"], "Yes",
     "Overall has been a nice experience. Major flaw is the utilities. Water/sewage/trash are prorated by floor, and "
     "we have been charged anywhere from $80-$175 for WATER ALONE on some months.",
     "The owner's reply thanks it for praising the team's kindness and the building's cleanliness and safety, and "
     "answers points on renters insurance charges and the espresso machine, so the staff, apartments and amenities "
     "themes are taken from it"),
    (48, "a year ago", 12, False, "full", "Positive", False, True, "Marissa", ["H1"], "Yes",
     "Marissa was awesome!! She explained everything in the showing and process.",
     None),
    (49, "a year ago", 12, False, "cut off", "Negative", True, False, None, ["P2"], "Yes",
     "Do yourself a favor and avoid this place at all costs! I had a terrible experience with this apartment "
     "complex. They didn't return my…",
     "Deposit theme and move-out taken from the owner's reply, which dates the move-out before the current "
     "management"),
    (50, "a year ago", 12, False, "cut off", "Negative", False, False, None, ["P3", "P5"], "Yes",
     "It's stupidly overpriced and poorly designed. The building has like 0 signs… The game room is terrible for "
     "hosting",
     None),
    (51, "a year ago", 12, False, "cut off", "Mixed", True, False, None, ["P2", "P3", "H3"], "Yes",
     "Great common area spaces and great for hosting. Gym is well equipped. Package service is great… Apartment "
     "itself was pretty average.",
     "The owner's reply answers points on utility costs and on move-in and move-out procedures that the copy cuts "
     "off, so the fees and move-out themes are taken from it"),
    (52, "Edited 2 years ago", 24, True, "cut off", "Negative", False, False, None, ["P2", "P3", "P4", "P5"], "Yes",
     "Do not rent here. We moved in thinking it was going to be a great; fun amenities, nice people, friendly staff "
     "etc... It was the opposite.",
     "The owner's reply dates the concerns to the previous management and answers points on fees and on deposits "
     "and move-out, so those themes are taken from it"),
    # Older reviews the earlier copies, which stopped at about a year, never reached.
    (63, "2 years ago", 24, False, "cut off", "Positive", False, True, "Tameka", ["H1"], "No",
     "I had the pleasure of working with Tameka today. I walked in without making an appointment and she kindly "
     "helped me with a self-guided tour, as she had to assist with the other appointment.",
     "Visitor on a tour"),
    (64, "2 years ago", 24, False, "cut off", "Positive", False, True, "Tamika", ["H1"], "No",
     "I first looked at The Landing Apartments in October/November 23. On my initial meeting I was met by Tamika, "
     "who took the time to sit with me and ask what I was looking for in an apartment.",
     "Written “Tamika”"),
    (65, "2 years ago", 24, False, "cut off", "Positive", False, True, "Daniel", ["H1"], "No",
     "Daniel was very helpful, knowledgeable, kind, and professional, showing us 3 units and answering all the "
     "questions we had. We've visited some 10 other apartments and he was by far the best leasing agent we "
     "interacted…",
     None),
    (66, "2 years ago", 24, False, "cut off", "Negative", True, False, None, ["P2"], "No",
     "Please avoid the landing as much as possible. 1. I've never gotten my deposit back. 2. Inform them on the "
     "phone calls about my termination of the lease, and they…",
     None),
    (67, "2 years ago", 24, False, "cut off", "Negative", False, True, None, ["P4"], "No",
     "It is truly unbelievable how below any sort of quality standard this apartment is. From our move-in "
     "experience -- in which the company spent over a month unable to figure out a technical glitch in order to get "
     "the lease signed…",
     "Posted under the same name as review 55, from a different Google account, two years earlier"),
    (68, "2 years ago", 24, False, "cut off", "Positive", False, True, "Daniel", ["H1"], "No",
     "I recently had the pleasure of working with Daniel from the leasing office while searching for my new "
     "apartment, and I must say, the experience was nothing short of exceptional.",
     None),
    (69, "2 years ago", 24, False, "cut off", "Positive", False, False, "AJ", ["H1"], "No",
     "I've had the pleasure of spending a few months at The Landing, and I must commend the maintenance team. Since "
     "the new administration took over, the service has been top-notch. AJ and his team are always prompt and "
     "efficient…",
     None),
    (70, "Edited 2 years ago", 24, True, "cut off", "Negative", False, True, None, ["P1"], "Yes",
     "Impossible to get in contact with. I've been trying to contact (email, phone, text, airbnb, etc.) anyone at "
     "the building in regard to leasing a unit for the past week and a half and haven't received anything.",
     "Prospective resident"),
    (71, "2 years ago", 24, False, "cut off", "Positive", False, True, "Tameka", ["H1"], "No",
     "I just put in an application after meeting with Tameka who showed me several available units and answered "
     "all my questions. I saw about a dozen nearby apartments, but meeting with Tameka really sealed the deal for "
     "me on The Landing…",
     "Applicant"),
    (72, "2 years ago", 24, False, "full", "Negative", False, False, None, ["P4", "P5"], "No",
     "If you want the smell of drugs and the sound of loud partying this is the place for you. Never had a good day "
     "here… maintenance is a creep who enters your apartment without permission.",
     None),
    (73, "Edited 2 years ago", 24, True, "full", "Positive", False, False, "William, Daniel and Bryan", ["H1", "H2"],
     "No", "Great place, nice team..Thank You William, Daniel, Bryan and rest of the House Keeping Team",
     None),
    (74, "3 years ago", 36, False, "cut off", "Positive", False, False, None, ["H2", "H3"], "No",
     "We love the neighborhood, a lot of cute coffee shops, restaurants and bars that are walking distance. The "
     "apartment itself is nice, we enjoy the newer appliances. In addition to the amenities there are several "
     "community events…",
     None),
    (75, "3 years ago", 36, False, "cut off", "Positive", True, False, None, ["H1", "H2"], "Yes",
     "I lived at the Landing when I moved to SF. It made me feel very safe and comfortable. Lots of nearby places "
     "to eat, shop, and a great view to downtown. Most of the staff was amazing, and their ambassadors are there "
     "to help you.",
     None),
    (76, "3 years ago", 36, False, "cut off", "Positive", False, True, "William", ["H1", "H3"], "Yes",
     "I love this space and all the amazing staff! I met William at one of the events and he was so genuine and "
     "kind! I truly enjoyed the event and he later showed me all the fancy amenities and services the building "
     "offers.",
     "Shown round after a building event"),
    (77, "3 years ago", 36, False, "full", "Positive", False, True, "Stephanie", ["H1", "H3"], "No",
     "Stephanie was professional and welcoming! The tour she took me on was informative and gave me a great idea of "
     "complex. The facilitates are clean and well maintained!… Based on the tour I received I would absolutely "
     "consider living here.",
     "Visitor on a tour"),
    (78, "3 years ago", 36, False, "cut off", "Mixed", False, False, "William", ["H1", "H3"], "No",
     "So, William at the front is fantastic. So are the building amenities! That's about where the fun ends.",
     "Cut off as it turns to what went wrong"),
    (79, "3 years ago", 36, False, "cut off", "Positive", False, True, "Tameka", ["H1"], "Yes",
     "No doubt the only reason I signed with The Landing is because of Tameka. I only signed up for a tour out of "
     "curiosity, but she exemplified such a high quality level of service, professionalism, and personality…",
     None),
    (80, "3 years ago", 36, False, "cut off", "Positive", False, True, "Tameka", ["H1", "H3"], "Yes",
     "Tameka gave us a great tour of The Landing - the facilities really stood out and we loved the idea of the "
     "communal feel she told us about. In the end we decided that for our first year in San Francisco we wanted a "
     "different experience…",
     "Toured and chose somewhere else"),
    (81, "3 years ago", 36, False, "full", "Positive", False, True, "Stephanie", ["H1", "H2", "H3"], "Yes",
     "What a great tour!! Stephanie showed us all the possible floor plans that fit our needs and desires. Very pet "
     "friendly with great facilities and many amenities. Ideally located for Caltrain but still a quiet "
     "neighborhood.",
     "Visitor on a tour"),
    (82, "3 years ago", 36, False, "cut off", "Positive", False, True, "Tameka", ["H1"], "No",
     "Although we didn't end up renting here. I would love to give a shoutout to Tameka. She showed us around the "
     "apartment, and her enthusiasm and friendliness made the whole tour feel like a breeze.",
     "Toured and chose somewhere else"),
    (83, "3 years ago", 36, False, "full", "Positive", False, False, None, ["H1", "H2"], "Yes",
     "The two young ladies in the office are beyond helpful. They are super nice and always without hesitation "
     "ready to help out with any questions or concerns that I have… The landing is in an amazing growing "
     "neighborhood as well.",
     None),
    (84, "3 years ago", 36, False, "full", "Positive", False, False, "William", ["H1", "H2"], "No",
     "I stayed at the short term rentals at the landing and absolutely recommend it! It's such a beautiful building "
     "in a really good neighbourhood close to transportation for commuters! Also, William at the front was so "
     "helpful throughout my stay…",
     "Short-term rental guest, not a resident"),
    (85, "3 years ago", 36, False, "cut off", "Negative", False, True, None, ["P4"], "No",
     "the worst property management ever… I went with my husband with high hopes to tour a unit only to find [the "
     "leasing agent] to be the rudest lady I’ve ever met ! She was very unprofessional…",
     "Staff name replaced with role; visitor on a tour"),
    (86, "3 years ago", 36, False, "full", "Negative", True, False, None, ["P2", "P3"], "Yes",
     "The check they sent for returning my deposit was clawbacked and taken out from my checking account without "
     "notice. There were also several instances of mismanagement from their accounting team that charged me "
     "violation fees when there was no violation.",
     None),
    (87, "Edited 3 years ago", 36, True, "full", "Positive", False, False, "Erica Harris and William", ["H1"],
     "Before edit",
     "We have enjoyed living at The Landing for years. We especially like Erica Harris and William who always go "
     "the extra mile for residents. Thanks to your team!",
     None),
    (88, "3 years ago", 36, False, "full", "Mixed", False, False, None, ["P1", "P3", "H2"], "Yes",
     "It's a nice place to live, but dealing with the billing procedures here is absolutely not worth it. Every "
     "single month brings new discrepancies and superfluous charges, with very poor support or help from anybody at "
     "The Landing.",
     None),
    (89, "3 years ago", 36, False, "full", "Positive", False, True, "Tameka", ["H1"], "Yes",
     "Tameka was an awesome agent - very friendly, competent, and thorough! Def ask for her",
     None),
    (90, "4 years ago", 48, False, "cut off", "Positive", True, False, None, ["H2", "H3"], "Yes",
     "I have loved my time at the landing. I’m unfortunately moving due to work but would stay another year if I "
     "could. The facilities are beautiful and I love the apt layouts. They utilize space very well to make them "
     "feel open.",
     "Moving out for work"),
    (91, "4 years ago", 48, False, "cut off", "Negative", True, False, None, ["P3"], "Yes",
     "I have finally moved out from this place and I can not be happier. I would not recommend this place to my "
     "friends, family or anyone who wants a good and comfortable condo in an apartment complex. The Landing is "
     "presented as luxury…",
     None),
    (92, "4 years ago", 48, False, "cut off", "Negative", False, True, None, ["P1"], "No",
     "I can't understand how this can be so overrated. I spent 4 days trying to schedule a tour as every call goes "
     "directly to voicemail and they don't answer emails.",
     "Prospective resident"),
    (93, "4 years ago", 48, False, "cut off", "Negative", False, True, None, [], "No",
     "So this was the strangest encounter for me regarding this apt. complex. I spoke to [a staff member] at the "
     "office, inquired about the apt I was looking for, she noted down my contact info and sent over all the "
     "details…",
     "Staff name replaced with role; cut off before it says what was strange"),
    (94, "4 years ago", 48, False, "full", "Positive", False, True, "Stephanie", ["H1", "H3"], "Yes",
     "Stephanie at The Landing was really helpful during the virtual tour I requested, and I had a great experience "
     "looking at the building amenities and several units.",
     "Virtual tour"),
    (95, "4 years ago", 48, False, "full", "Positive", False, False, None, ["H1"], "Yes",
     "My maintenance request was handled very promptly and professionally, I came home to a thoughtful notecard "
     "detailing what had been done",
     None),
    (96, "4 years ago", 48, False, "full", "Positive", False, True, "Erica", ["H1"], "No",
     "Erica was awesome! We really enjoyed our tour at the Landing.",
     "Visitor on a tour"),
    (97, "Edited 4 years ago", 48, True, "cut off", "Positive", False, True, None, ["H1"], "Yes",
     "Fantastic, communication, w/ flexible open mindedness, I was kindly tolerated while bumbling through app.",
     None),
    (98, "5 years ago", 60, False, "cut off", "Mixed", True, False, "Ku, Kim and Marie", ["P1", "P4", "H1"], "No",
     "Had a very unpleasant experience and moved out early. The day-to-day staff (Ku, Kim, Marie!) were AMAZING. "
     "The management office unfortunately was not. There was a change in attitude and responsiveness immediately "
     "after I signed the lease.",
     None),
    (99, "Edited 5 years ago", 60, True, "cut off", "Mixed", True, False, None, ["P2"], "No",
     "Update 12/17/2020: After several weeks of negotiation and a postal fiasco with the check, I’ve received my "
     "full security deposit back. While I’m not happy with the process for getting this issue resolved…",
     None),
    (100, "5 years ago", 60, False, "cut off", "Negative", False, True, None, [], "No",
     "Having lived in \"luxury\" apartment buildings before, The Landing could do so much better! It started off "
     "great until our move-in date. We worked with [a leasing agent] to kick start everything…",
     "Staff name replaced with role; cut off before it says what went wrong at move-in"),
    (101, "Edited 5 years ago", 60, True, "cut off", "Mixed", False, False, None, ["P5"], "No",
     "TLDR: I had some issues with noise/management earlier, but they’ve mostly been…",
     None),
    (102, "5 years ago", 60, False, "full", "Positive", False, False, None, [], "No",
     "Landing is very helpful in arranging temporary housing for their clients and, as someone on the Apartment "
     "Community side of things, they are a pleasure to work with.",
     "Reads as being about Landing, the furnished-rental company, from someone at a partner apartment community, "
     "rather than about this building"),
    (103, "6 years ago", 72, False, "cut off", "Positive", True, False, None, ["H1", "H2", "H3"], "No",
     "I lived at The Landing for over a year and had an incredible experience. The location, building, roof, gym "
     "and amenities are all fantastic and very well kept. The property is excellently managed and the staff goes "
     "out of their way…",
     None),
    (104, "6 years ago", 72, False, "cut off", "Positive", False, True, "Marie, Ane and Jen", ["H1"], "No",
     "The Landing has been a phenomenal place to live. What has highlighted the experience is the Resident "
     "Ambassador team of Marie, Ane and Jen. They make everyday happier & easier. Truly the easiest move-in of my "
     "life…",
     None),
    (105, "6 years ago", 72, False, "cut off", "Mixed", False, False, None, ["P5", "H3"], "No",
     "Stayed here for a month via my employer relocation and overall wouldn’t recommend. The gym, game room and "
     "lobby are nice but the apartments are cheaply finished with exposed fire sprinkler piping in unit in "
     "particular being an eye sore.",
     "A month's stay on an employer relocation, not a lease"),
    (106, "6 years ago", 72, False, "cut off", "Mixed", False, False, None, ["P5", "H1", "H2"], "No",
     "The Landing has a great building and the best staff onsite. Overall, its a good place to live - just choose "
     "your units wisely. Read noise and smell issues below. Avoid southside units facing Pennsylvania…",
     "Unit numbers removed"),
    (107, "7 years ago", 84, False, "cut off", "Positive", False, True, None, ["H1", "H2"], "No",
     "I feel like I'm living in a 5 stars hotel. Everything works perfectly, the service is a 10. My husband and I "
     "moved to the building one week ago and everything has been so smooth.",
     None),
    (108, "7 years ago", 84, False, "cut off", "Positive", False, True, "Martina", ["H1"], "No",
     "My pup and I were probably within first 5 people to move here couple weeks ago… right from the get go we were "
     "met with such warmth from the mgmt team and [my pup]'s favorite -Martina-…",
     "The pet's name is left out"),
    (109, "7 years ago", 84, False, "full", "Positive", False, False, None, ["H1", "H2", "H3"], "No",
     "This building is amazing! The amenities are top of the line, the interiors are beautiful, and the staff is "
     "beyond accommodating. I love the neighborhood and cal train is 1 minute walk away.",
     None),
    (110, "7 years ago", 84, False, "full", "Positive", False, False, None, ["H1", "H2", "H3"], "No",
     "I just moved in here last week and I couldn't be more happy. The staff is phenomenal and are super helpful "
     "with anything that you need. Everything is brand new and the amenities are definitely great.",
     None),
]

WATCH = [
    "Review 26 (about Jan 2026) calls the building's practices “illegal, shady, predatory”. The owner's "
    "reply ties it to a lease buy-out clause.",
    "Review 12 praised the building a year ago (the owner's reply thanks them for it) and has since been edited to "
    "a negative review.",
    "Reviews 54 and 55 are one household's account of one unpaid deposit (the owner's replies say so), so that "
    "deposit counts twice in the deposit and former-resident figures.",
    "Reviews 2+ years old describe the building before the current management company, which the owner's replies "
    "say took over in late November 2024 (11, 49, 52). Review 59 dates a further change in management to "
    "mid-2026.",
    "Review 102 reads as being about Landing, the furnished-rental company, rather than this building. It is "
    "coded positive with no theme and is five years old, so it moves none of the 12-month figures.",
]

# The Latest Update card, for this copy only: what it shows against the copy
# before it, and what changed on the page with it. build() refuses to publish it
# under any other copy date, so the next refresh rewrites it rather than carrying
# these words forward. Like the assessment, a point may name a "metric" the page
# computes and prints in front of it -- "new", "first_seen", "replies_added",
# "tone" or "theme:<code>", each against the earlier copy -- so no count is
# typed here and the findings cite review numbers.
UPDATE = {
    "copied": "2026-12-14",
    "shows": [
        {"metric": "new", "lead": "Every new review is positive",
         "finding": "Each praises the management and staff: communication and a real response since new leadership "
                    "arrived (62), a property that has felt well taken care of since the change in management in "
                    "mid-2026 (59), responsive and approachable management (60), and a Saturday tour with Marissa, "
                    "whom the owner's replies name as the property manager (61). Reviews 59, 60 and 62 are from "
                    "residents, and the owner's reply to 59 says that resident is staying another year."},
        {"metric": "tone", "lead": "The last six months read less negative",
         "finding": "Three complaints from May and June have moved out of the window (14, 15, 17), and the new "
                    "reviews are all positive (59, 60, 61, 62). The complaints from July to October are still inside "
                    "it (3, 4, 8, 10, 11, 12, 54, 55), so the window is still more negative than the year before."},
        {"metric": "replies_added", "lead": "Every new review has a reply",
         "finding": "The owner answered each within two weeks (59, 60, 61, 62) and replied to the long-time "
                    "resident's review (57). The household's two reviews about its unpaid refund are unchanged "
                    "(54, 55), and the owner's replies to them, from two months ago, still say the account is under "
                    "review."},
        {"metric": "first_seen", "lead": "The copy now reaches back to 2019",
         "finding": "Sorted by relevance rather than date, it holds reviews the earlier copies never reached. They "
                    "read warmer, praising leasing agents by name (65, 71, 77, 96) and the amenities and events "
                    "(74, 76, 103), and they raise the same deposit and billing complaints as today (66, 86, 88). "
                    "They count in a period of their own, 2+ years ago, and move none of the 12-month figures."},
        {"metric": "theme:H3", "lead": "Amenities and community are noticed again",
         "finding": "Review 60 praises the well-maintained amenities, and the owner's reply to 59 thanks it for "
                    "noticing the community upkeep, the resident events and the holiday decorations its cut-off "
                    "text praised. A review from September said the monthly social events had been dropped (4)."},
    ],
    "page": [
        "Reviews 2+ years old are a period of their own on the tone chart and in the tables, and the figures that "
        "used to compare against everything older than a year now compare against the year before, 12 to 23 months "
        "ago.",
        "Older reviews were recoded where the owner's reply names what the cut-off text raised (25, 26, 30, 39, 42, "
        "45, 46, 47, 51, 52): deposit accounting, the café and co-working space, utility billing and staff thanked "
        "by name.",
        "The new reviews are 59 to 62 and the older ones seen for the first time are 63 to 110, numbered newest "
        "first. Every number the findings cite still points where it did.",
        "The copy holds none of the star ratings left without text, probably because a list sorted by relevance "
        "puts them last, and three reviews with text that earlier copies had are missing too (14, 29, 38). They "
        "stay on the page until a copy sorted newest first shows whether they are still up.",
    ],
}

# The Bottom Line card's two columns. Each point names the theme whose count the
# page prints before it ("7 of 33 reviews this year"), so no count is typed here;
# "metric": "replies" prints the owner's reply rate instead. "former" adds how many
# of those reviews came from people who have moved out. Findings cite review
# numbers, and "do" is the suggested next step.
ASSESSMENT = {
    "strengths": [
        {"theme": "H1", "lead": "The on-site team",
         "finding": "The newest reviews praise the team: communication and a real answer since new leadership "
                    "arrived (62), responsive and approachable management (60), a team that is kind and welcoming "
                    "(59) and a Saturday tour with Marissa (61). Tours still draw praise (16, 58), and Lina is named "
                    "again and again (19, 21, 22).",
         "do": "Keep the follow-through these reviews describe, a real answer whenever a resident reaches out, and "
               "make it the standard the complaints from earlier in the year say was missing."},
        {"metric": "replies", "lead": "Public replies to reviews",
         "finding": "Every new review had a reply within two weeks (59, 60, 61, 62), and the long-time resident's review "
                    "now has one too (57). Two replies still thank an earlier, positive version of a review since "
                    "rewritten as a complaint (12, 22).",
         "do": "Keep replying within days, and answer what reviews 12 and 22 say now rather than leaving replies "
               "to their earlier versions."},
        {"theme": "H2", "lead": "The apartments themselves",
         "finding": "A resident of three units since 2020 says the building is still well maintained (57), a new "
                    "review says the property has felt well taken care of since the change in management (59), and "
                    "even critical reviewers call the building nice (6, 20). Older reviews praise the views, ceilings "
                    "and appliances (42) and, back to 2019, the interiors (109).",
         "do": "Lead tours and marketing with the views, light and finishes, and close the service gaps that make "
               "residents say it isn't worth the price (10, 18)."},
        {"theme": "H3", "lead": "Amenities and community",
         "finding": "A new review praises the well-maintained amenities (60), and the owner's reply to another "
                    "thanks it for noticing the resident events and holiday decorations (59). Others name the "
                    "conference room (9), and the owner's replies to older reviews credit the café and the "
                    "co-working space (39, 45).",
         "do": "Keep the resident events going: a review from September said the monthly social events had been "
               "dropped (4), and a new one praised them, according to the owner's reply (59)."},
    ],
    "improvements": [
        {"theme": "P2", "former": True, "lead": "Move-out and deposits",
         "finding": "The household's refund of nearly $6,000 is still the subject of two reviews (54, 55), and the "
                    "owner's replies, now two months old, say it is under review. Beside it sit a deposit check "
                    "months late (17), a hard move-out (20), a deposit account the owner's reply says was "
                    "reopened (26) and a final bill another reply offers to review (25). Reviews from earlier "
                    "years describe the same (66, 86, 99).",
         "do": "Close out the refund in reviews 54 and 55 and reply publicly once it is paid; audit move-out "
               "against California's 21-day deadline for returning a deposit or an itemized statement (Civil Code "
               "§1950.5), offer a walkthrough before move-out so charges are not a surprise, and pay refunds by "
               "ACH, as the owner's reply to review 31 already promised."},
        {"theme": "P4", "lead": "Staff conduct",
         "finding": "Staff described as rude, condescending, disorganized or unprofessional (3, 8, 15, 17, 20), "
                    "management called incompetent (3, 4, 55), and turnover noted (22, 24). None of the new reviews "
                    "raises it, and each praises the staff (59, 60, 61, 62).",
         "do": "Coach the on-site team on resident service, follow up on review 8 internally, and hand residents "
               "over properly when staff change."},
        {"theme": "P1", "lead": "Responsiveness",
         "finding": "Emails, calls and office visits that went unanswered, including a renewal negotiation after "
                    "five emails (6), a deposit (17) and a final lease a week before move-in (3), and a reviewer who "
                    "says the website, email and phone are run by AI (14). The newest reviews say this has turned "
                    "(60, 62).",
         "do": "Hold a response standard, such as every email and call answered within one business day; check "
               "that questions the AI assistant can't answer reach a person; and send renewal questions straight "
               "to leasing, since an unanswered renewal is revenue at risk."},
        {"theme": "P3", "lead": "Fees and value",
         "finding": "Charges outside the lease until challenged (4), package lockers that charge residents who are "
                    "away (12), and rent seen as poor value for the service (10, 12, 18). Greedy is the word "
                    "several reviewers reach for (3, 4, 26), and billing complaints run back years (47, 86, 88).",
         "do": "Give every resident a one-page fee schedule at signing, audit the charges reviewers say were not "
               "in the lease, and give residents who are away longer to collect a package before the lockers "
               "charge."},
        {"theme": "P5", "lead": "Building and community upkeep",
         "finding": "A small, busy gym (10, 25), common areas less well kept and social events dropped (4), alarms "
                    "sounding all day (11), and the elevators, BBQ grills and common areas a current resident "
                    "raised, according to the owner's reply (6). The newest reviews describe a building well taken "
                    "care of (59, 60).",
         "do": "Keep up the events and common-area upkeep the new reviews notice, look at the gym at peak hours, "
               "give residents advance notice of alarm tests, and follow up on the elevators and BBQ grills raised "
               "in review 6."},
    ],
}

TONES = ("Positive", "Mixed", "Negative", "Unclear", "No text")
TEXTS = ("full", "cut off", "none")
REPLIES = ("Yes", "Before edit", "No")
# The coding a recode can change; an excerpt or note rewritten in place is not one.
CODED = ("tone", "themes", "former_resident", "about_leasing", "staff_praised")
# Days to a month, for moving a carried review's age on to this copy's date.
MONTH_DAYS = 30.44


def month_back(n):
    y, m = COPIED.year, COPIED.month - n
    while m < 1:
        m += 12
        y -= 1
    return datetime.date(y, m, 1)


def span(newest, oldest):
    a, b = month_back(oldest), month_back(newest)
    if a.year == b.year:
        return f"{a:%b}–{b:%b %Y}"
    return f"{a:%b %Y}–{b:%b %Y}"


def months_between(earlier, later):
    return round((later - earlier).days / MONTH_DAYS)


def previous_copy():
    """The newest stored copy older than this one -- the other half of the diff -- or None."""
    older = sorted(p for p in SNAPSHOTS.glob("*.json") if p.stem < COPIED.isoformat())
    return json.loads(older[-1].read_text(encoding="utf-8")) if older else None


def carry(row, prev_copied):
    """A review this copy does not have, as it was last coded, aged to this copy.

    Its months are counted from the copy it was last SEEN in, not the last copy:
    `seen_months_ago` keeps the age Google showed then, so a review carried twice
    is not aged twice. Every coded field stays as it was."""
    row = dict(row)
    seen = row.get("carried_from") or prev_copied
    base = row.get("seen_months_ago", row["months_ago"])
    row["months_ago"] = base + months_between(datetime.date.fromisoformat(seen), COPIED)
    row["seen_months_ago"] = base
    row["carried_from"] = seen
    return row


def changes_since(prev, reviews):
    """What moved between the stored copy and this one, by review number.

    A review whose months_ago went DOWN has been edited since: aging only ever
    adds months, and Google dates an edited review by its latest edit. A review
    the last copy did not have is new only if it is young enough to have been
    posted since; an older one is a review that copy did not reach."""
    was = {r["n"]: r for r in prev["reviews"]}
    now = {r["n"]: r for r in reviews}
    both = sorted(set(was) & set(now))
    fresh = sorted(set(now) - set(was))
    gap = months_between(datetime.date.fromisoformat(prev["copied"]), COPIED)
    edited = [n for n in both if now[n]["months_ago"] < was[n]["months_ago"]
              or (now[n]["edited"] and not was[n]["edited"])]
    return {
        "since": prev["copied"],
        "new": [n for n in fresh if now[n]["months_ago"] <= gap],
        "first_seen": [n for n in fresh if now[n]["months_ago"] > gap],
        "gone": [{k: was[n][k] for k in ("n", "shown", "tone", "themes", "excerpt")}
                 for n in sorted(set(was) - set(now))],
        "edited": edited,
        "reply_added": [n for n in both if was[n]["owner_reply"] == "No" and now[n]["owner_reply"] != "No"],
        "recoded": [n for n in both if n not in edited and any(was[n][k] != now[n][k] for k in CODED)],
        "aged_out": [n for n in both if was[n]["months_ago"] < 12 <= now[n]["months_ago"]],
        "aged_two_years": [n for n in both if was[n]["months_ago"] < 24 <= now[n]["months_ago"]],
        "carried": sorted(n for n in now if now[n].get("carried_from")),
    }


def build():
    codes = [t[0] for t in THEMES]
    prev = previous_copy()
    was = {r["n"]: r for r in prev["reviews"]} if prev else {}
    listed = {r["n"]: i for i, r in enumerate(prev["reviews"])} if prev else {}
    rows = []
    for i, r in enumerate(REVIEWS):
        n, shown, months, edited, text, tone, former, leasing, staff, themes, reply, excerpt, note = r
        assert tone in TONES and text in TEXTS and reply in REPLIES, (n, tone, text, reply)
        assert set(themes) <= set(codes), (n, themes)
        assert (text == "none") == (tone == "No text") == (excerpt is None), n
        assert n not in CARRIED, ("carried reviews are taken from the last copy, not retyped", n)
        rows.append(({
            "n": n, "shown": shown, "months_ago": months, "edited": edited, "text": text, "tone": tone,
            "former_resident": former, "about_leasing": leasing, "staff_praised": staff,
            "themes": [c for c in codes if c in themes], "owner_reply": reply, "excerpt": excerpt, "note": note,
        }, i))
    typed = {row["n"] for row, _ in rows}
    assert len(typed) == len(rows), "a review number is used twice"
    # Carried means "in the last copy, not in this one": anything else is a slip.
    assert CARRIED <= set(was) - typed, ("CARRIED names a review the last copy did not have, or this one does",
                                         sorted(CARRIED - (set(was) - typed)))
    rows += [(carry(was[n], prev["copied"]), len(REVIEWS)) for n in sorted(CARRIED)]
    # Newest first; within a month, as the last copy listed them, then this copy's own.
    rows.sort(key=lambda t: (t[0]["months_ago"], listed.get(t[0]["n"], 10_000 + t[1])))
    reviews = [row for row, _ in rows]

    # A new review takes the next number. Reusing a retired one would read as an
    # edit to whatever review last held it.
    assert not was or all(n > max(was) for n in typed - set(was)), "new reviews must take the next numbers"

    # The tallies made by hand for this copy (14 Dec 2026), counted from the paste
    # before this script ran, so a slip in a row cannot change the view unnoticed.
    year = [r for r in reviews if r["months_ago"] < 12]
    old = [r for r in reviews if 12 <= r["months_ago"] < 24]
    early = [r for r in reviews if r["months_ago"] >= 24]
    count = lambda rows, code: sum(code in r["themes"] for r in rows)
    assert (len(reviews), len(year), len(old), len(early)) == (109, 34, 26, 49)
    assert {c: (count(year, c), count(old, c), count(early, c)) for c in codes} == {
        "P1": (7, 3, 4), "P3": (7, 5, 4), "P4": (10, 2, 5), "P5": (7, 2, 5), "P2": (6, 6, 4), "P6": (1, 0, 0),
        "H1": (9, 11, 31), "H2": (6, 5, 13), "H3": (4, 5, 12)}
    assert [sum(r["tone"] == "Negative" for r in rows) for rows in (year, old, early)] == [13, 7, 11]
    assert [sum(r["owner_reply"] == "Yes" for r in rows) for rows in (year, old, early)] == [29, 20, 16]

    for side in ("strengths", "improvements"):
        for item in ASSESSMENT[side]:
            assert item.get("theme") in codes or item.get("metric") == "replies", item["lead"]
            assert item["lead"] and item["finding"] and item["do"], item["lead"]

    # Update notes describe one copy: published under another date they would
    # report last time's news as this time's.
    assert UPDATE["copied"] == COPIED.isoformat(), "UPDATE describes another copy; rewrite it for this one"
    metrics = {"new", "first_seen", "replies_added", "tone"} | {"theme:" + c for c in codes}
    for item in UPDATE["shows"]:
        assert item["lead"] and item["finding"], item
        assert item.get("metric") is None or item["metric"] in metrics, item["metric"]
    assert all(UPDATE["page"]), "an empty page note"

    # A copy that reaches past two years gets a period for those reviews, so the
    # year before is compared with the year before rather than with everything.
    deep = bool(early)
    periods = ([{"key": "early", "label": "2+ years ago", "min": 24, "max": None}] if deep else []) + [
        {"key": "old", "label": "12–23 months ago" if deep else "12+ months ago", "min": 12,
         "max": 23 if deep else None},
        {"key": "prior", "label": span(6, 11), "min": 6, "max": 11},
        {"key": "recent", "label": span(0, 5), "min": 0, "max": 5},
    ]
    out = {
        "_comment": "Written by scripts/build_reviews_json.py, which holds the hand coding. Never edit by hand.",
        "property": "the-landing",
        "building": "The Landing",
        "address": "1395 22nd Street, San Francisco 94107",
        "source": "Google Maps review list, sorted by relevance, copied by hand",
        "copied": COPIED.isoformat(),
        "star_ratings": False,
        "periods": periods,
        "themes": [{"code": c, "kind": k, "label": lab, "definition": d, "says": s} for c, k, lab, d, s in THEMES],
        "reviews": reviews,
        "watch": WATCH,
        "assessment": ASSESSMENT,
        "update": UPDATE,
    }
    if prev:
        ch = changes_since(prev, reviews)
        # This copy's own hand count of what moved, checked like the tallies above.
        assert (ch["new"], ch["first_seen"], [g["n"] for g in ch["gone"]], ch["edited"], ch["reply_added"]) == (
            [59, 60, 61, 62], list(range(63, 111)), [], [], [57]), ch
        assert (ch["recoded"], ch["aged_out"], ch["aged_two_years"], ch["carried"]) == (
            [25, 26, 30, 39, 42, 45, 46, 47, 51, 52], [27, 28, 29, 30, 31, 32], [52], sorted(CARRIED)), ch
        out["changes"] = ch
        out["previous"] = {
            "copied": prev["copied"], "periods": prev["periods"],
            "reviews": [{k: r[k] for k in ("n", "months_ago", "tone", "themes", "owner_reply", "former_resident")}
                        for r in prev["reviews"]],
        }
    return out


def snapshot(data):
    """This copy as coded, for the next copy to be compared against."""
    return {"_comment": f"The {data['copied']} copy as coded then: the other half of the next copy's diff. "
                        "Written by scripts/build_reviews_json.py; never edit by hand.",
            "copied": data["copied"], "periods": data["periods"], "reviews": data["reviews"]}


if __name__ == "__main__":
    data = build()
    OUT.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    SNAPSHOTS.mkdir(parents=True, exist_ok=True)
    (SNAPSHOTS / f"{data['copied']}.json").write_text(
        json.dumps(snapshot(data), ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"wrote {OUT.relative_to(ROOT)}: {len(data['reviews'])} reviews, "
          f"periods {', '.join(p['label'] for p in data['periods'])}")
    ch = data.get("changes")
    if ch:
        print(f"since {ch['since']}: new {ch['new']}, first seen {len(ch['first_seen'])}, "
              f"gone {[g['n'] for g in ch['gone']]}, edited {ch['edited']}, reply added {ch['reply_added']}, "
              f"recoded {ch['recoded']}, aged out {ch['aged_out']}, two years {ch['aged_two_years']}, "
              f"carried {len(ch['carried'])}")
