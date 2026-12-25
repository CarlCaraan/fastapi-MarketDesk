"""Curated Rotation categories: five representative U.S.-listed stocks each, not an official index."""

BENCHMARK = 'SPY'

CATEGORIES = (
    ('ai', 'Artificial Intelligence', 'AI models, applications and infrastructure', ('NVDA', 'MSFT', 'GOOGL', 'META', 'PLTR')),
    ('semiconductor', 'Semiconductor', 'Companies designing chips', ('NVDA', 'AMD', 'AVGO', 'QCOM', 'MRVL')),
    ('chip-manufacturing', 'Chip Manufacturing', 'Companies producing physical chips', ('TSM', 'INTC', 'GFS', 'UMC', 'TXN')),
    ('semiconductor-equipment', 'Semiconductor Equipment', 'Machines used to make and test chips', ('ASML', 'AMAT', 'LRCX', 'KLAC', 'TER')),
    ('memory', 'Memory & Storage', 'DRAM, NAND and data storage', ('MU', 'SNDK', 'SKHY', 'WDC', 'STX')),
    ('cloud', 'Cloud Computing', 'Remote computing and storage', ('MSFT', 'AMZN', 'GOOGL', 'ORCL', 'CRWV')),
    ('cybersecurity', 'Cybersecurity', 'Protection against cyberattacks', ('CRWD', 'PANW', 'FTNT', 'ZS', 'NET')),
    ('saas', 'Software as a Service', 'Subscription-based software', ('CRM', 'NOW', 'ADBE', 'INTU', 'WDAY')),
    ('data-centers', 'Data Centers', 'Facilities that host servers', ('EQIX', 'DLR', 'IRM', 'APLD', 'CORZ')),
    ('robotics', 'Robotics', 'Automated machines and industrial robots', ('ISRG', 'TER', 'ROK', 'SYM', 'CGNX')),
    ('quantum', 'Quantum Computing', 'Computing with quantum mechanics', ('IONQ', 'RGTI', 'QBTS', 'QUBT', 'IBM')),
    ('iot', 'Internet of Things', 'Connected devices and sensors', ('QCOM', 'HON', 'CSCO', 'NXPI', 'PTC')),
)

COMPANIES = {
    'ADBE': 'Adobe', 'AMAT': 'Applied Materials', 'AMD': 'AMD', 'AMZN': 'Amazon',
    'APLD': 'Applied Digital', 'ASML': 'ASML', 'AVGO': 'Broadcom', 'CGNX': 'Cognex', 'CORZ': 'Core Scientific', 'CRM': 'Salesforce',
    'CRWD': 'CrowdStrike', 'CRWV': 'CoreWeave', 'CSCO': 'Cisco', 'DLR': 'Digital Realty', 'EQIX': 'Equinix',
    'FTNT': 'Fortinet', 'GFS': 'GlobalFoundries', 'GOOGL': 'Alphabet', 'HON': 'Honeywell', 'IBM': 'IBM',
    'INTC': 'Intel', 'INTU': 'Intuit', 'IONQ': 'IonQ', 'IRM': 'Iron Mountain', 'ISRG': 'Intuitive Surgical',
    'KLAC': 'KLA', 'LRCX': 'Lam Research', 'META': 'Meta', 'MRVL': 'Marvell', 'MSFT': 'Microsoft',
    'MU': 'Micron', 'NET': 'Cloudflare', 'NOW': 'ServiceNow', 'NVDA': 'NVIDIA', 'NXPI': 'NXP',
    'ORCL': 'Oracle', 'PANW': 'Palo Alto Networks', 'PLTR': 'Palantir', 'PTC': 'PTC', 'QBTS': 'D-Wave Quantum',
    'QCOM': 'Qualcomm', 'QUBT': 'Quantum Computing Inc.', 'RGTI': 'Rigetti', 'ROK': 'Rockwell Automation',
    'SKHY': 'SK hynix', 'SNDK': 'Sandisk', 'STX': 'Seagate', 'SYM': 'Symbotic', 'TER': 'Teradyne',
    'TSM': 'TSMC', 'TXN': 'Texas Instruments', 'UMC': 'UMC', 'WDAY': 'Workday', 'WDC': 'Western Digital', 'ZS': 'Zscaler',
}

# Known tickers beyond the five: name and matching category keys.
# An empty tuple is a known ticker that fits no category. Unknown tickers are also shown outside.
TRACKED = {
    'ANT': ('Anthropic', ('ai',)),
    'QQQM': ('Invesco NASDAQ 100 ETF', ()),
    'TSLA': ('Tesla', ('robotics',)),
    'VTI': ('Vanguard Total Stock Market ETF', ()),
    'WMT': ('Walmart', ()),
}
