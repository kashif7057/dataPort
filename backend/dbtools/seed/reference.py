"""Reference data for the seed generator (Indian context). Kept small and explicit so the
generator has no third-party dependency and output is fully reproducible."""

COMPANY_NAME = "DataPort Demo Pvt Ltd"
COMPANY_STATE_CODE = "32"  # Kerala: intra-state supplies -> CGST + SGST, others -> IGST
COMPANY_BANK_ACCOUNT = "HDFC-50200012345678"

# state, GST state code, cities, weight (share of vendors)
STATES = [
    ("Kerala", "32", ["Kochi", "Thiruvananthapuram", "Kozhikode", "Thrissur"], 22),
    ("Karnataka", "29", ["Bengaluru", "Mysuru", "Mangaluru"], 16),
    ("Tamil Nadu", "33", ["Chennai", "Coimbatore", "Madurai"], 14),
    ("Maharashtra", "27", ["Mumbai", "Pune", "Nagpur"], 14),
    ("Delhi", "07", ["New Delhi"], 9),
    ("Telangana", "36", ["Hyderabad"], 8),
    ("Gujarat", "24", ["Ahmedabad", "Surat"], 6),
    ("West Bengal", "19", ["Kolkata"], 4),
    ("Uttar Pradesh", "09", ["Noida", "Lucknow"], 4),
    ("Haryana", "06", ["Gurugram"], 3),
]

FIRST_NAMES = [
    "Aarav", "Aditya", "Akhil", "Amal", "Anand", "Anjali", "Anusha", "Arjun", "Asha", "Deepa",
    "Devika", "Divya", "Farhan", "Fathima", "Gautam", "Gopika", "Harish", "Imran", "Jithin", "Kavya",
    "Kiran", "Lakshmi", "Manoj", "Meera", "Mohammed", "Nandana", "Naveen", "Neha", "Nikhil", "Pooja",
    "Pranav", "Priya", "Rahul", "Rajesh", "Ramesh", "Reshma", "Riya", "Rohan", "Sanjay", "Sara",
    "Shreya", "Sneha", "Sreejith", "Suresh", "Swathi", "Tanvi", "Varun", "Vidya", "Vishnu", "Zainab",
]
LAST_NAMES = [
    "Nair", "Menon", "Pillai", "Kurian", "Thomas", "Varghese", "Iyer", "Reddy", "Rao", "Sharma",
    "Verma", "Gupta", "Patel", "Shah", "Joshi", "Kulkarni", "Deshpande", "Banerjee", "Das", "Khan",
    "Ansari", "Siddiqui", "Hegde", "Shetty", "Krishnan", "Raman", "Joseph", "George", "Mathew", "Singh",
]

# category -> (name suffixes, GST rate %, TDS section, TDS rate %, lognormal mu/sigma of taxable INR, expense GL account)
VENDOR_CATEGORIES = {
    "IT Services":         (["Technologies", "Infotech", "Software Solutions", "Systems"], 18, "194J", 10, 11.3, 0.9, ("5100", "IT Services Expense")),
    "Consulting":          (["Consulting", "Advisory", "Associates", "Partners LLP"],       18, "194J", 10, 11.6, 0.8, ("5500", "Consulting & Professional Fees")),
    "Logistics":           (["Logistics", "Cargo Movers", "Transport Co", "Freight"],       12, "194C", 2,  10.4, 0.8, ("5200", "Freight & Logistics")),
    "Facilities":          (["Facility Services", "Maintenance", "Housekeeping"],            18, "194C", 2,  10.2, 0.7, ("5400", "Facilities & Maintenance")),
    "Marketing":           (["Media", "Creatives", "Advertising", "Digital"],                18, "194C", 2,  11.0, 1.0, ("5600", "Marketing & Advertising")),
    "Office Supplies":     (["Stationers", "Office Mart", "Supplies"],                      12, None,   0,  8.9,  0.7, ("5300", "Office Supplies")),
    "Raw Materials":       (["Industries", "Polymers", "Metals", "Chemicals"],              18, None,   0,  12.2, 0.9, ("5700", "Raw Materials Consumed")),
    "Telecom & Utilities": (["Telecom", "Power", "Networks"],                               18, "194C", 2,  10.0, 0.6, ("5800", "Telecom & Utilities")),
}
VENDOR_CATEGORY_WEIGHTS = {
    "IT Services": 14, "Consulting": 10, "Logistics": 16, "Facilities": 12, "Marketing": 10,
    "Office Supplies": 12, "Raw Materials": 18, "Telecom & Utilities": 8,
}
VENDOR_NAME_PREFIXES = [
    "Sree", "Malabar", "Coastal", "Sahyadri", "Deccan", "Western Ghats", "Indus", "Ganga", "Kaveri",
    "Nila", "Periyar", "Vertex", "Nimbus", "Apex", "Lotus", "Peacock", "Banyan", "Monsoon", "Spice Route",
    "Trident", "Orion", "Pinnacle", "Zenith", "Harbour", "Silverline", "Greenfield", "Bluewave", "Sunrise",
    "Evergreen", "Crescent", "Anchor", "Keystone", "Meridian", "Saffron", "Tusker", "Backwater", "Kayal",
]

INVOICE_DESCRIPTIONS = {
    "IT Services": ["Annual software licence renewal", "Cloud hosting charges", "Application support services", "Laptop AMC", "Network maintenance"],
    "Consulting": ["Statutory audit fees", "Tax advisory retainer", "Legal consultation", "Process improvement engagement"],
    "Logistics": ["Inbound freight charges", "Outbound shipment", "Warehouse handling", "Courier services"],
    "Facilities": ["Housekeeping services", "Security services", "Electrical maintenance", "HVAC servicing"],
    "Marketing": ["Digital campaign", "Print advertisement", "Event sponsorship", "Social media management"],
    "Office Supplies": ["Stationery purchase", "Printer cartridges", "Pantry supplies", "Office furniture"],
    "Raw Materials": ["Polymer granules", "Steel coils", "Packaging material", "Industrial chemicals"],
    "Telecom & Utilities": ["Leased line rental", "Mobile postpaid bill", "Electricity charges", "Internet bandwidth"],
}

DEPARTMENTS = ["Finance", "IT", "Operations", "Sales", "Marketing", "HR", "Administration", "Procurement"]
DEPT_CODES = {"Finance": "FIN", "IT": "IT", "Operations": "OPS", "Sales": "SAL", "Marketing": "MKT",
              "HR": "HR", "Administration": "ADM", "Procurement": "PRC"}
REGIONS = [("South", "S", "Kerala"), ("West", "W", "Maharashtra"), ("North", "N", "Delhi")]

# Which cost-centre departments typically book each vendor category
CATEGORY_DEPARTMENTS = {
    "IT Services": ["IT"], "Consulting": ["Finance", "HR", "Administration"], "Logistics": ["Operations", "Procurement"],
    "Facilities": ["Administration"], "Marketing": ["Marketing", "Sales"], "Office Supplies": ["Administration", "Finance", "HR"],
    "Raw Materials": ["Procurement", "Operations"], "Telecom & Utilities": ["IT", "Administration"],
}

# designation, grade, annual CTC range in INR lakh
DESIGNATIONS = [
    ("Associate", "G1", 3.5, 5.5, 30),
    ("Senior Associate", "G2", 5.5, 9.0, 28),
    ("Specialist", "G3", 9.0, 14.0, 18),
    ("Manager", "G4", 14.0, 24.0, 14),
    ("Senior Manager", "G5", 24.0, 38.0, 7),
    ("Director", "G6", 38.0, 60.0, 3),
]

BANK_IFSC_PREFIXES = ["HDFC0", "ICIC0", "SBIN0", "UTIB0", "FDRL0", "KKBK0", "IBKL0"]

GL_ACCOUNTS = {
    "1010": ("Bank - HDFC Current Account", "asset"),
    "1410": ("Input CGST", "asset"),
    "1411": ("Input SGST", "asset"),
    "1412": ("Input IGST", "asset"),
    "2100": ("Accounts Payable - Trade", "liability"),
    "2210": ("TDS Payable", "liability"),
    "2220": ("PF Payable", "liability"),
    "2230": ("Professional Tax Payable", "liability"),
    "2300": ("Salaries Payable", "liability"),
    "6100": ("Salaries & Wages", "expense"),
}
for _cat, (_s, _g, _ts, _tr, _mu, _sd, (_code, _name)) in VENDOR_CATEGORIES.items():
    GL_ACCOUNTS[_code] = (_name, "expense")
