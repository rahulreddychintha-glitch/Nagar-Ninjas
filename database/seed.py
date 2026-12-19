import json
from datetime import datetime, timedelta, timezone

from ai_engine.analysis import analyze_report
from backend.authentication.auth import hash_password
from database.database import get_db


def _iso_ago(days: int = 0, hours: int = 0, minutes: int = 0) -> str:
    dt = datetime.now(timezone.utc) - timedelta(days=days, hours=hours, minutes=minutes)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


DEMO_USERS = [
    ("Rahul Reddy", "rahul123", "rahul@nagarninjas.demo", "", "Guntur, Andhra Pradesh", "citizen", 1, "Civic volunteer tracking roads, streetlights & drainage in Guntur."),
    ("Nagar Ninjas Admin", "admin", "admin@nagarninjas.demo", "", "Vijayawada, Andhra Pradesh", "admin", 1, "Official platform moderation, verification & AI triage desk."),
    ("Ananya Sharma", "ananya_civic", "ananya@nagarninjas.demo", "", "Vijayawada, Andhra Pradesh", "citizen", 1, "Urban planner & citizen journalist. Making every ward visible."),
    ("Karthik Rao", "karthik_vja", "karthik@nagarninjas.demo", "", "Vijayawada, Andhra Pradesh", "citizen", 0, "Daily commuter highlighting pothole & traffic safety spots."),
    ("Priya Nair", "priya_hyd", "priya@nagarninjas.demo", "", "Hyderabad, Telangana", "citizen", 1, "Community advocate for clean sanitation and safe streets."),
    ("Suresh Babu", "suresh_gnt", "suresh@nagarninjas.demo", "", "Guntur, Andhra Pradesh", "citizen", 0, "Shop owner in Arundelpet. Reporting water & waste issues."),
    ("Meera Krishnan", "meera_vizag", "meera@nagarninjas.demo", "", "Visakhapatnam, Andhra Pradesh", "citizen", 0, "Student volunteer focused on LED streetlighting & parks."),
    ("Vikram Varma", "vikram_wgl", "vikram@nagarninjas.demo", "", "Warangal, Telangana", "citizen", 0, "Engineer mapping broken pipes and drainage bottlenecks."),
    ("Divya Patel", "divya_tpt", "divya@nagarninjas.demo", "", "Tirupati, Andhra Pradesh", "citizen", 0, "Healthcare worker advocating for hygienic public spaces."),
    ("Arjun Deshmukh", "arjun_nlr", "arjun@nagarninjas.demo", "", "Nellore, Andhra Pradesh", "citizen", 0, "Neighborhood coordinator helping elders report local issues."),
    ("Sneha Kulkarni", "sneha_hyd", "sneha@nagarninjas.demo", "", "Hyderabad, Telangana", "citizen", 0, "Cycling enthusiast reporting footpaths & road hazards."),
    ("Rohan Verma", "rohan_gnt", "rohan@nagarninjas.demo", "", "Guntur, Andhra Pradesh", "citizen", 0, "Photographer documenting civic maintenance needs."),
]

DEMO_REPORTS = [
    {
        "user": "karthik_vja",
        "title": "Major road cave-in & deep potholes at Benz Circle junction",
        "description": "Severe major road damage with multiple deep potholes and a partial asphalt collapse right beside the main bus stand crossing. Two-wheelers have skidded twice this morning during rush hour.",
        "category": "Roads",
        "images": ["/static/images/issue_road_1.svg"],
        "video": "/static/videos/reel_roads.mp4",
        "location": "Vijayawada, Andhra Pradesh",
        "address": "Benz Circle Main Road, Ward 12",
        "additional_info": "Near the pedestrian signal and city bus stop.",
        "duration_days": 14,
        "people_affected": "thousands",
        "safety_risk": True,
        "status": "Work in Progress",
        "department": "Roads & Engineering Department",
        "resolution_info": "Temporary barricades placed; resurfacing crew scheduled overnight.",
        "days_ago": 5,
    },
    {
        "user": "priya_hyd",
        "title": "Overflowing sewage drain flooding school lane",
        "description": "Blocked storm drain causing severe overflowing sewage and stagnant toxic water right outside the primary school gate and colony clinic. Serious public health hazard for children and residents.",
        "category": "Drainage",
        "images": ["/static/images/issue_drainage_1.svg"],
        "video": "/static/videos/reel_drainage.mp4",
        "location": "Hyderabad, Telangana",
        "address": "Ameerpet Lane 4, Opposite Primary School",
        "additional_info": "Multiple households affected for over a week.",
        "duration_days": 9,
        "people_affected": "hundreds",
        "safety_risk": True,
        "status": "Assigned",
        "department": "Drainage & Sewerage Department",
        "resolution_info": "",
        "days_ago": 4,
    },
    {
        "user": "rahul123",
        "title": "Burst municipal water supply pipe wasting clean water",
        "description": "Major burst blue water supply pipe along the broken curb gushing clean drinking water rapidly onto the residential lane. Entire street facing low water pressure and waterlogging.",
        "category": "Water",
        "images": ["/static/images/burst_water_pipe.jpg"],
        "video": "/static/videos/reel_water.mp4",
        "location": "Guntur, Andhra Pradesh",
        "address": "Brodipet 3rd Lane, Near Market Corner",
        "additional_info": "Water has been flowing continuously since early morning.",
        "duration_days": 3,
        "people_affected": "hundreds",
        "safety_risk": True,
        "status": "Under Review",
        "department": "Water Supply & Pipeline Wing",
        "resolution_info": "",
        "days_ago": 1,
    },
    {
        "user": "rahul123",
        "title": "Broken streetlight pole near bus stop — dark intersection",
        "description": "Streetlight has not been working for the last five days leaving the entire pedestrian crossing and bus stop pitch dark after 6 PM. Commuters and elders feel unsafe walking here.",
        "category": "Electricity",
        "images": ["/static/images/issue_light_1.svg"],
        "video": "/static/videos/reel_light.mp4",
        "location": "Guntur, Andhra Pradesh",
        "address": "Lakshmipuram Main Road, Near Bus Stop",
        "additional_info": "Pole #GNT-418 wiring box also looks loose.",
        "duration_days": 5,
        "people_affected": "hundreds",
        "safety_risk": True,
        "status": "Pending",
        "department": "",
        "resolution_info": "",
        "days_ago": 2,
    },
    {
        "user": "vikram_wgl",
        "title": "Open manhole cover on busy college road",
        "description": "Dangerous open manhole in the middle of the footpath right outside the engineering college bus stand. Two cyclists narrowly escaped falling into it last evening.",
        "category": "Drainage",
        "images": ["/static/images/issue_drainage_2.svg"],
        "video": "",
        "location": "Warangal, Telangana",
        "address": "Hanamkonda College Road, Ward 9",
        "additional_info": "Marked temporarily with a wooden branch by locals.",
        "duration_days": 4,
        "people_affected": "thousands",
        "safety_risk": True,
        "status": "Pending",
        "department": "",
        "resolution_info": "",
        "days_ago": 1,
    },
    {
        "user": "suresh_gnt",
        "title": "Overflowing garbage dump beside Arundelpet market",
        "description": "Mixed market and household garbage has accumulated around the municipal bin for 4 days without collection. Strong foul odour and stray animals scattering waste across the lane.",
        "category": "Sanitation",
        "images": ["/static/images/issue_sanitation_1.svg"],
        "video": "/static/videos/reel_sanitation.mp4",
        "location": "Guntur, Andhra Pradesh",
        "address": "Arundelpet 6th Line, Market Corner",
        "additional_info": "Collection truck skipped this lane since Tuesday.",
        "duration_days": 4,
        "people_affected": "dozens",
        "safety_risk": False,
        "status": "Assigned",
        "department": "Sanitation & Solid Waste Management",
        "resolution_info": "",
        "days_ago": 3,
    },
    {
        "user": "meera_vizag",
        "title": "Damaged bus shelter railing & cracked concrete footpath",
        "description": "Rusted broken metal railing and tilted concrete slabs on the footpath outside the main road bus shelter. Difficult for elderly citizens and wheelchair users to access safely.",
        "category": "Public Infrastructure",
        "images": ["/static/images/issue_infra_1.svg"],
        "video": "/static/videos/reel_infra.mp4",
        "location": "Visakhapatnam, Andhra Pradesh",
        "address": "MVP Colony Double Road, Bus Shelter 2",
        "additional_info": "Roof panel also rattles during heavy wind.",
        "duration_days": 12,
        "people_affected": "hundreds",
        "safety_risk": True,
        "status": "Under Review",
        "department": "Public Infrastructure & Parks",
        "resolution_info": "",
        "days_ago": 6,
    },
    {
        "user": "ananya_civic",
        "title": "No morning drinking water supply for entire colony",
        "description": "Complete water supply outage affecting nearly 120 households in the residential colony for the last 6 days. Residents forced to purchase private water tankers daily.",
        "category": "Water",
        "images": ["/static/images/issue_water_2.svg"],
        "video": "",
        "location": "Vijayawada, Andhra Pradesh",
        "address": "Patamata Auto Nagar Block C",
        "additional_info": "Overhead tank valve reportedly jammed.",
        "duration_days": 6,
        "people_affected": "hundreds",
        "safety_risk": True,
        "status": "Work in Progress",
        "department": "Water Supply & Pipeline Wing",
        "resolution_info": "Valve replacement underway by field engineers.",
        "days_ago": 3,
    },
    {
        "user": "divya_tpt",
        "title": "Exposed live electrical wires hanging near hospital lane",
        "description": "Damaged junction box with exposed sparking live wire dangling low beside the pedestrian walkway near the district clinic. Immediate electrocution hazard during rain.",
        "category": "Electricity",
        "images": ["/static/images/issue_light_2.svg"],
        "video": "",
        "location": "Tirupati, Andhra Pradesh",
        "address": "SVIMS Approach Road, Ward 18",
        "additional_info": "Sparking noticed twice after sunset.",
        "duration_days": 2,
        "people_affected": "thousands",
        "safety_risk": True,
        "status": "Assigned",
        "department": "Electrical & Street Lighting Wing",
        "resolution_info": "",
        "days_ago": 1,
    },
    {
        "user": "sneha_hyd",
        "title": "Deep pothole patch near Jubilee Hills cycling track",
        "description": "Multiple broken asphalt patches and gravel spillover across the left commuter lane causing cyclists and scooters to swerve abruptly into fast traffic.",
        "category": "Roads",
        "images": ["/static/images/issue_road_2.svg"],
        "video": "",
        "location": "Hyderabad, Telangana",
        "address": "Road No. 36 Junction, Jubilee Hills",
        "additional_info": "Worsened after last week's rain shower.",
        "duration_days": 10,
        "people_affected": "hundreds",
        "safety_risk": True,
        "status": "Resolved",
        "department": "Roads & Engineering Department",
        "resolution_info": "Cold-mix asphalt patching completed and inspected.",
        "days_ago": 12,
    },
    {
        "user": "arjun_nlr",
        "title": "Minor garbage accumulation along park entrance lane",
        "description": "Small pile of dry leaves and plastic wrappers collected near the eastern gate of the neighborhood park for two days. Requesting regular morning sweeping.",
        "category": "Sanitation",
        "images": ["/static/images/issue_sanitation_2.svg"],
        "video": "",
        "location": "Nellore, Andhra Pradesh",
        "address": "Magunta Layout Park East Gate",
        "additional_info": "Cosmetic sanitation issue, no drain blockage.",
        "duration_days": 2,
        "people_affected": "few",
        "safety_risk": False,
        "status": "Pending",
        "department": "",
        "resolution_info": "",
        "days_ago": 2,
    },
    {
        "user": "rohan_gnt",
        "title": "Three consecutive LED streetlights repaired on Park Road",
        "description": "Walkway outside the children's park was dark for over a week. Following citizen reports, electrical maintenance restored all three LED poles.",
        "category": "Electricity",
        "images": ["/static/images/issue_light_1.svg"],
        "video": "",
        "location": "Guntur, Andhra Pradesh",
        "address": "Collectorate Park Road, Ward 7",
        "additional_info": "Verified working after 7:30 PM.",
        "duration_days": 7,
        "people_affected": "dozens",
        "safety_risk": False,
        "status": "Resolved",
        "department": "Electrical & Street Lighting Wing",
        "resolution_info": "Timers and LED drivers replaced on poles 14, 15, and 16.",
        "days_ago": 10,
    },
    {
        "user": "ananya_civic",
        "title": "Sewage overflow reported again near Governorpet crossroad",
        "description": "Similar overflowing sewage and blocked storm drain grate reported by shopkeepers near Governorpet crossroad. Stagnant water pooling on both sides of the busy market junction.",
        "category": "Drainage",
        "images": ["/static/images/issue_drainage_1.svg"],
        "video": "",
        "location": "Vijayawada, Andhra Pradesh",
        "address": "Governorpet Crossroad, Beside Pharmacy Lane",
        "additional_info": "Needs desilting jetting machine.",
        "duration_days": 6,
        "people_affected": "hundreds",
        "safety_risk": True,
        "status": "Pending",
        "department": "",
        "resolution_info": "",
        "days_ago": 1,
    },
    {
        "user": "meera_vizag",
        "title": "Broken park bench and faded zebra crossing paint",
        "description": "One wooden bench inside the morning walkers' park has a cracked slat, and the nearby zebra crossing paint is slightly faded.",
        "category": "Public Infrastructure",
        "images": ["/static/images/issue_infra_2.svg"],
        "video": "",
        "location": "Visakhapatnam, Andhra Pradesh",
        "address": "RK Beach Walkway Park",
        "additional_info": "Minor maintenance request.",
        "duration_days": 8,
        "people_affected": "dozens",
        "safety_risk": False,
        "status": "Under Review",
        "department": "Public Infrastructure & Parks",
        "resolution_info": "",
        "days_ago": 7,
    },
    {
        "user": "vikram_wgl",
        "title": "Suspected dirty water contamination in morning tap supply",
        "description": "Several homes on the inner lane received muddy, contaminated drinking water with foul smell for the last two mornings. Health risk if consumed without boiling.",
        "category": "Water",
        "images": ["/static/images/issue_water_2.svg"],
        "video": "",
        "location": "Warangal, Telangana",
        "address": "Kazipet Railway Colony Lane 2",
        "additional_info": "Pipeline passes close to an old drain.",
        "duration_days": 2,
        "people_affected": "hundreds",
        "safety_risk": True,
        "status": "Assigned",
        "department": "Water Supply & Pipeline Wing",
        "resolution_info": "",
        "days_ago": 2,
    },
    {
        "user": "karthik_vja",
        "title": "Abandoned construction debris narrowing hospital road",
        "description": "Pile of broken bricks and gravel left on the left shoulder near the clinic entrance for 5 days, causing traffic bottlenecks for ambulances and autos.",
        "category": "Other",
        "images": ["/static/images/issue_other_1.svg"],
        "video": "",
        "location": "Vijayawada, Andhra Pradesh",
        "address": "Suryaraopet Clinic Road, Ward 14",
        "additional_info": "Needs debris clearance truck.",
        "duration_days": 5,
        "people_affected": "hundreds",
        "safety_risk": True,
        "status": "Pending",
        "department": "",
        "resolution_info": "",
        "days_ago": 3,
    },
    {
        "user": "divya_tpt",
        "title": "Public toilet water tap leaking near bus stand",
        "description": "Non-stop leakage from two taps inside the municipal public restroom wing wasting water and making the floor slippery for travelers.",
        "category": "Public Infrastructure",
        "images": ["/static/images/issue_infra_1.svg"],
        "video": "",
        "location": "Tirupati, Andhra Pradesh",
        "address": "APS RTC Central Bus Stand South Wing",
        "additional_info": "Slip hazard near entrance tiles.",
        "duration_days": 3,
        "people_affected": "hundreds",
        "safety_risk": False,
        "status": "Resolved",
        "department": "Public Infrastructure & Parks",
        "resolution_info": "Washers replaced and floor signage added.",
        "days_ago": 9,
    },
    {
        "user": "rohan_gnt",
        "title": "Blocked storm drain grate near Arundelpet school",
        "description": "Plastic waste and silt blocking the storm drain causing waterlogging after evening showers. Similar to nearby drainage issues reported this week.",
        "category": "Drainage",
        "images": ["/static/images/issue_drainage_2.svg"],
        "video": "",
        "location": "Guntur, Andhra Pradesh",
        "address": "Arundelpet 4th Line, Near School Gate",
        "additional_info": "Drain grate needs manual desilting.",
        "duration_days": 4,
        "people_affected": "dozens",
        "safety_risk": True,
        "status": "Under Review",
        "department": "Drainage & Sewerage Department",
        "resolution_info": "",
        "days_ago": 2,
    },
]

DEMO_REPRESENTATIVES = [
    ("K. Srinivasulu", "Ward Corporator (Sample)", "Roads & Engineering Department", "Guntur, Andhra Pradesh", "Ward 12 - Brodipet", "roads.guntur@example.gov.demo", "Mon–Fri, 10 AM – 4 PM"),
    ("M. Padmavathi", "Assistant Engineer (Sample)", "Electrical & Street Lighting Wing", "Guntur, Andhra Pradesh", "Ward 7 - Lakshmipuram", "lighting.guntur@example.gov.demo", "Mon–Sat, 9:30 AM – 5 PM"),
    ("R. Venkateswara Rao", "Municipal Commissioner Office (Sample)", "Drainage & Sewerage Department", "Vijayawada, Andhra Pradesh", "Circle 2 - Benz Circle", "drainage.vja@example.gov.demo", "Mon–Fri, 10 AM – 5 PM"),
    ("S. Lakshmi Devi", "Zone Officer (Sample)", "Water Supply & Pipeline Wing", "Vijayawada, Andhra Pradesh", "Ward 21 - Patamata", "water.vja@example.gov.demo", "Mon–Sat, 9 AM – 3 PM"),
    ("P. Rajeshwari", "Deputy Ward Representative (Sample)", "Drainage & Sewerage Department", "Hyderabad, Telangana", "Circle 10 - Ameerpet", "drainage.hyd@example.gov.demo", "Mon–Fri, 10 AM – 4:30 PM"),
    ("T. Narasimha Murthy", "Sanitation Supervisor (Sample)", "Sanitation & Solid Waste Management", "Guntur, Andhra Pradesh", "Ward 5 - Arundelpet", "sanitation.gnt@example.gov.demo", "Mon–Sat, 8 AM – 2 PM"),
    ("V. Bhavani", "Public Works Officer (Sample)", "Public Infrastructure & Parks", "Visakhapatnam, Andhra Pradesh", "Zone 3 - MVP Colony", "infra.vizag@example.gov.demo", "Mon–Fri, 10 AM – 5 PM"),
    ("N.Harish Kumar", "Electrical Safety Inspector (Sample)", "Electrical & Street Lighting Wing", "Tirupati, Andhra Pradesh", "Ward 18 - SVIMS Road", "power.tpt@example.gov.demo", "Mon–Sat, 9:30 AM – 4:30 PM"),
]


def seed_demo_data() -> None:
    conn = get_db()
    try:
        count = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        if count > 0:
            return

        # 1. Insert sample contributor rows (locked — no usable local passwords)
        user_ids: dict[str, int] = {}
        for full_name, username, email, _pw, loc, role, verified, bio in DEMO_USERS:
            cur = conn.execute(
                """
                INSERT INTO users (full_name, username, email, password_hash, profile_picture, bio, location, account_type, is_verified_demo, is_demo, created_at)
                VALUES (?, ?, ?, ?, '', ?, ?, ?, ?, 1, ?)
                """,
                (full_name, username, email, "!supabase-managed-no-local-password", bio, loc, role, verified, _iso_ago(days=30)),
            )
            user_ids[username] = cur.lastrowid

        # 2. Insert representatives
        for rep in DEMO_REPRESENTATIVES:
            conn.execute(
                """
                INSERT INTO representatives (name, role, department, location, ward, contact_email, office_hours, is_demo)
                VALUES (?, ?, ?, ?, ?, ?, ?, 1)
                """,
                rep,
            )

        # 3. Insert demo reports with real AI prioritisation scores
        existing_for_ai: list[dict] = []
        report_ids: list[int] = []
        for idx, item in enumerate(DEMO_REPORTS, start=1):
            uid = user_ids[item["user"]]
            created = _iso_ago(days=item["days_ago"], hours=(idx % 8))
            ai_res = analyze_report(
                title=item["title"],
                description=item["description"],
                category=item["category"],
                location=item["location"],
                address=item["address"],
                additional_info=item["additional_info"],
                image_count=len(item["images"]),
                has_video=bool(item["video"]),
                has_coords=False,
                duration_days=item["duration_days"],
                people_affected=item["people_affected"],
                safety_risk_flag=item["safety_risk"],
                existing_reports=existing_for_ai,
            )
            code = f"NN-2026-{idx:05d}"
            cur = conn.execute(
                """
                INSERT INTO reports (
                    complaint_code, user_id, title, description, category,
                    image_paths, video_path, location, address, additional_info,
                    duration_days, people_affected, safety_risk,
                    ai_priority_score, ai_priority_band, ai_analysis, duplicate_count,
                    status, assigned_department, internal_notes, resolution_info,
                    is_demo, is_hidden, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 0, ?, ?)
                """,
                (
                    code, uid, item["title"], item["description"], item["category"],
                    json.dumps(item["images"]), item["video"], item["location"],
                    item["address"], item["additional_info"], item["duration_days"],
                    item["people_affected"], 1 if item["safety_risk"] else 0,
                    ai_res["priority_score"], ai_res["priority_band"],
                    json.dumps(ai_res), ai_res["duplicate_count"],
                    item["status"], item["department"],
                    "Sample demo triage note — awaiting real field confirmation." if item["department"] else "",
                    item["resolution_info"], created, _iso_ago(days=max(0, item["days_ago"] - 1)),
                ),
            )
            rep_id = cur.lastrowid
            report_ids.append(rep_id)
            existing_for_ai.append({
                "id": rep_id,
                "complaint_code": code,
                "title": item["title"],
                "description": item["description"],
                "category": item["category"],
                "location": item["location"],
                "status": item["status"],
            })

            # Transparent timeline entries
            conn.execute(
                """
                INSERT INTO complaint_history (report_id, previous_status, new_status, updated_by_id, updated_by_name, department, remarks, created_at)
                VALUES (?, NULL, 'Pending', ?, ?, '', 'Sample report submitted by citizen.', ?)
                """,
                (rep_id, uid, item["user"], created),
            )
            conn.execute(
                """
                INSERT INTO complaint_history (report_id, previous_status, new_status, updated_by_id, updated_by_name, department, remarks, created_at)
                VALUES (?, 'Pending', 'Pending', NULL, 'Nagar Ninjas AI Engine (rules-v1.0.0)', '', ?, ?)
                """,
                (rep_id, f"AI priority analysis completed: {ai_res['priority_score']}% ({ai_res['priority_band']}).", created),
            )
            if item["status"] != "Pending":
                conn.execute(
                    """
                    INSERT INTO complaint_history (report_id, previous_status, new_status, updated_by_id, updated_by_name, department, remarks, created_at)
                    VALUES (?, 'Pending', ?, ?, 'Nagar Ninjas Admin (Admin)', ?, ?, ?)
                    """,
                    (
                        rep_id,
                        item["status"],
                        user_ids["admin"],
                        item["department"],
                        item["resolution_info"] or f"Status moved to {item['status']} for demo workflow illustration.",
                        _iso_ago(days=max(0, item["days_ago"] - 1)),
                    ),
                )

        # 4. Sample follows
        follow_pairs = [
            ("rahul123", "ananya_civic"), ("rahul123", "karthik_vja"), ("rahul123", "priya_hyd"),
            ("ananya_civic", "rahul123"), ("karthik_vja", "rahul123"), ("suresh_gnt", "rahul123"),
            ("rohan_gnt", "rahul123"), ("priya_hyd", "meera_vizag"), ("meera_vizag", "divya_tpt"),
            ("vikram_wgl", "ananya_civic"), ("sneha_hyd", "priya_hyd"), ("divya_tpt", "rahul123"),
        ]
        for a, b in follow_pairs:
            conn.execute(
                "INSERT OR IGNORE INTO follows (follower_id, following_id, created_at) VALUES (?, ?, ?)",
                (user_ids[a], user_ids[b], _iso_ago(days=8)),
            )

        # 5. Sample likes
        citizen_keys = [u[1] for u in DEMO_USERS if u[5] == "citizen"]
        for r_idx, rep_id in enumerate(report_ids):
            for c_idx in range(3 + (r_idx % 5)):
                ck = citizen_keys[(r_idx + c_idx) % len(citizen_keys)]
                conn.execute(
                    "INSERT OR IGNORE INTO likes (user_id, report_id, created_at) VALUES (?, ?, ?)",
                    (user_ids[ck], rep_id, _iso_ago(days=1)),
                )

        # 6. Sample saved reports for rahul123
        for rep_id in (report_ids[0], report_ids[1], report_ids[6]):
            conn.execute(
                "INSERT OR IGNORE INTO saved_reports (user_id, report_id, created_at) VALUES (?, ?, ?)",
                (user_ids["rahul123"], rep_id, _iso_ago(days=1)),
            )

        # 7. Sample comments
        sample_comments = [
            (0, "ananya_civic", "I passed here this morning — the left lane really needs urgent barricading!"),
            (0, "rahul123", "Boosting this so the Roads department sees the traffic hazard."),
            (1, "sneha_hyd", "Stagnant water right outside a school gate is a major health risk. Hope it gets cleared fast."),
            (2, "suresh_gnt", "Same low pressure in Brodipet 4th lane since morning. Confirmed!"),
            (2, "rohan_gnt", "Thanks for uploading clear photo evidence, Rahul."),
            (3, "suresh_gnt", "Very dark after 6:30 PM near this bus stop. Definitely high priority."),
            (4, "ananya_civic", "Open manholes should always be flagged Critical for human verification."),
            (6, "rahul123", "Accessibility for senior citizens matters a lot. Good catch!"),
            (8, "karthik_vja", "Live wires near a hospital lane are terrifying — hope Electrical Wing responds today."),
            (9, "priya_hyd", "Awesome to see a Resolved report with clear follow-up details!"),
        ]
        for r_i, uname, txt in sample_comments:
            conn.execute(
                "INSERT INTO comments (report_id, user_id, comment_text, created_at) VALUES (?, ?, ?, ?)",
                (report_ids[r_i], user_ids[uname], txt, _iso_ago(hours=r_i + 3)),
            )

        # 8. Sample messages
        sample_msgs = [
            ("ananya_civic", "rahul123", "Hey Rahul! Thanks for reporting the burst water pipe in Brodipet. Is water still leaking?", 18),
            ("rahul123", "ananya_civic", "Hi Ananya, yes it's still flowing heavily. I attached the photo and video evidence.", 16),
            ("ananya_civic", "rahul123", "Great, I saw the AI scored it High priority. Sharing the link with our ward volunteers!", 12),
            ("admin", "rahul123", "Hello Rahul, your complaint NN-2026-00003 is currently Under Review by our triage team.", 5),
            ("suresh_gnt", "rahul123", "Bro, the streetlight near Lakshmipuram bus stop is also flickering on the next pole.", 2),
            ("karthik_vja", "rahul123", "Did you check the Benz Circle pothole update? They started work overnight!", 26),
        ]
        for sender, receiver, msg, hrs in sample_msgs:
            conn.execute(
                "INSERT INTO messages (sender_id, receiver_id, message, is_read, created_at) VALUES (?, ?, ?, ?, ?)",
                (user_ids[sender], user_ids[receiver], msg, 0 if hrs <= 5 else 1, _iso_ago(hours=hrs)),
            )

        # 9. Sample notifications for rahul123
        rahul_notifs = [
            (user_ids["admin"], report_ids[2], "Status update for NN-2026-00003: Under Review. Assigned to Water Supply & Pipeline Wing.", "status_update", 0, 5),
            (user_ids["suresh_gnt"], report_ids[2], "@suresh_gnt commented on \"Burst municipal water supply pipe wasting clean water\".", "comment", 0, 8),
            (user_ids["ananya_civic"], report_ids[3], "@ananya_civic supported your report: \"Broken streetlight pole near bus stop\".", "like", 0, 11),
            (user_ids["ananya_civic"], None, "New message from @ananya_civic: Sharing the link with our ward volunteers!", "message", 1, 12),
            (None, None, "Civic Notice: All reports labelled [DEMO] are hackathon demonstration data.", "announcement", 1, 24),
        ]
        for actor, rid, text, ntype, read, hrs in rahul_notifs:
            conn.execute(
                """
                INSERT INTO notifications (user_id, actor_id, report_id, notification_text, notification_type, is_read, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (user_ids["rahul123"], actor, rid, text, ntype, read, _iso_ago(hours=hrs)),
            )

        conn.commit()
    finally:
        conn.close()
