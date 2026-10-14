"""Static Nifty 50 universe snapshot used for real-data imports.

LIMITATION (survivorship bias): this is a single point-in-time list of constituents. Historical backtests
over this list implicitly assume today's members were members in the past. Historical membership data is
not bundled; supply it via configuration to remove this bias.
"""

NIFTY50_SNAPSHOT_DATE = "2025-03 (verify against NSE before use)"

NIFTY50 = [
    ("ADANIENT", "Adani Enterprises", "Metals & Mining"), ("ADANIPORTS", "Adani Ports & SEZ", "Services"),
    ("APOLLOHOSP", "Apollo Hospitals", "Healthcare"), ("ASIANPAINT", "Asian Paints", "Consumer"),
    ("AXISBANK", "Axis Bank", "Banking"), ("BAJAJ-AUTO", "Bajaj Auto", "Automobile"),
    ("BAJFINANCE", "Bajaj Finance", "Financial Services"), ("BAJAJFINSV", "Bajaj Finserv", "Financial Services"),
    ("BEL", "Bharat Electronics", "Capital Goods"), ("BHARTIARTL", "Bharti Airtel", "Telecom"),
    ("CIPLA", "Cipla", "Pharma"), ("COALINDIA", "Coal India", "Oil Gas & Fuels"),
    ("DRREDDY", "Dr. Reddy's Laboratories", "Pharma"), ("EICHERMOT", "Eicher Motors", "Automobile"),
    ("ETERNAL", "Eternal (Zomato)", "Consumer Services"), ("GRASIM", "Grasim Industries", "Construction Materials"),
    ("HCLTECH", "HCL Technologies", "IT"), ("HDFCBANK", "HDFC Bank", "Banking"),
    ("HDFCLIFE", "HDFC Life Insurance", "Financial Services"), ("HEROMOTOCO", "Hero MotoCorp", "Automobile"),
    ("HINDALCO", "Hindalco Industries", "Metals & Mining"), ("HINDUNILVR", "Hindustan Unilever", "FMCG"),
    ("ICICIBANK", "ICICI Bank", "Banking"), ("INDUSINDBK", "IndusInd Bank", "Banking"),
    ("INFY", "Infosys", "IT"), ("ITC", "ITC", "FMCG"), ("JIOFIN", "Jio Financial Services", "Financial Services"),
    ("JSWSTEEL", "JSW Steel", "Metals & Mining"), ("KOTAKBANK", "Kotak Mahindra Bank", "Banking"),
    ("LT", "Larsen & Toubro", "Construction"), ("M&M", "Mahindra & Mahindra", "Automobile"),
    ("MARUTI", "Maruti Suzuki India", "Automobile"), ("NESTLEIND", "Nestle India", "FMCG"),
    ("NTPC", "NTPC", "Power"), ("ONGC", "Oil & Natural Gas Corporation", "Oil Gas & Fuels"),
    ("POWERGRID", "Power Grid Corporation of India", "Power"), ("RELIANCE", "Reliance Industries", "Oil Gas & Fuels"),
    ("SBILIFE", "SBI Life Insurance", "Financial Services"), ("SBIN", "State Bank of India", "Banking"),
    ("SHRIRAMFIN", "Shriram Finance", "Financial Services"), ("SUNPHARMA", "Sun Pharmaceutical Industries", "Pharma"),
    ("TATACONSUM", "Tata Consumer Products", "FMCG"), ("TATAMOTORS", "Tata Motors", "Automobile"),
    ("TATASTEEL", "Tata Steel", "Metals & Mining"), ("TCS", "Tata Consultancy Services", "IT"),
    ("TECHM", "Tech Mahindra", "IT"), ("TITAN", "Titan Company", "Consumer"), ("TRENT", "Trent", "Retail"),
    ("ULTRACEMCO", "UltraTech Cement", "Construction Materials"), ("WIPRO", "Wipro", "IT"),
]
