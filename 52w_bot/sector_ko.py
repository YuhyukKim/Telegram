# Yahoo Finance(모닝스타 체계 기반) Sector/Industry 국문 매핑
SECTOR_KO = {
    'Basic Materials': '소재', 'Communication Services': '커뮤니케이션', 'Consumer Cyclical': '경기소비재',
    'Consumer Defensive': '필수소비재', 'Energy': '에너지', 'Financial Services': '금융', 'Healthcare': '헬스케어',
    'Industrials': '산업재', 'Real Estate': '부동산', 'Technology': 'IT', 'Utilities': '유틸리티',
}
INDUSTRY_KO = {
    # Basic Materials
    'Agricultural Inputs': '농업자재', 'Aluminum': '알루미늄', 'Building Materials': '건축자재', 'Chemicals': '화학',
    'Coking Coal': '원료탄', 'Copper': '구리', 'Gold': '금', 'Lumber & Wood Production': '목재',
    'Other Industrial Metals & Mining': '비철금속·광업', 'Other Precious Metals & Mining': '귀금속·광업',
    'Paper & Paper Products': '제지', 'Silver': '은', 'Specialty Chemicals': '특수화학', 'Steel': '철강',
    # Communication Services
    'Advertising Agencies': '광고대행', 'Broadcasting': '방송', 'Electronic Gaming & Multimedia': '게임·멀티미디어',
    'Entertainment': '엔터테인먼트', 'Internet Content & Information': '인터넷 플랫폼', 'Publishing': '출판',
    'Telecom Services': '통신서비스',
    # Consumer Cyclical
    'Apparel Manufacturing': '의류 제조', 'Apparel Retail': '의류 소매', 'Auto & Truck Dealerships': '자동차 딜러',
    'Auto Manufacturers': '자동차', 'Auto Parts': '자동차부품', 'Department Stores': '백화점',
    'Footwear & Accessories': '신발·액세서리', 'Furnishings, Fixtures & Appliances': '가구·가전',
    'Gambling': '카지노·게이밍', 'Home Improvement Retail': '홈인테리어 소매', 'Internet Retail': '온라인 유통',
    'Leisure': '레저', 'Lodging': '호텔·숙박', 'Luxury Goods': '명품', 'Packaging & Containers': '포장재',
    'Personal Services': '개인서비스', 'Recreational Vehicles': '레저차량', 'Residential Construction': '주택건설',
    'Resorts & Casinos': '리조트·카지노', 'Restaurants': '외식', 'Specialty Retail': '전문소매',
    'Textile Manufacturing': '섬유', 'Travel Services': '여행서비스',
    # Consumer Defensive
    'Beverages - Brewers': '맥주', 'Beverages - Non-Alcoholic': '음료', 'Beverages - Wineries & Distilleries': '주류',
    'Confectioners': '제과', 'Discount Stores': '할인점', 'Education & Training Services': '교육',
    'Farm Products': '농산물', 'Food Distribution': '식품유통', 'Grocery Stores': '식료품 소매',
    'Household & Personal Products': '생활용품·화장품', 'Packaged Foods': '가공식품', 'Tobacco': '담배',
    # Energy
    'Oil & Gas Drilling': '석유가스 시추', 'Oil & Gas E&P': '석유가스 탐사·생산', 'Oil & Gas Equipment & Services': '석유가스 장비·서비스',
    'Oil & Gas Integrated': '통합 석유가스', 'Oil & Gas Midstream': '석유가스 미드스트림', 'Oil & Gas Refining & Marketing': '정유',
    'Thermal Coal': '연료탄', 'Uranium': '우라늄',
    # Financial Services
    'Asset Management': '자산운용', 'Banks - Diversified': '은행', 'Banks - Regional': '지역은행',
    'Capital Markets': '증권·자본시장', 'Credit Services': '여신금융', 'Financial Conglomerates': '금융지주',
    'Financial Data & Stock Exchanges': '금융데이터·거래소', 'Insurance - Diversified': '종합보험',
    'Insurance - Life': '생명보험', 'Insurance - Property & Casualty': '손해보험', 'Insurance - Reinsurance': '재보험',
    'Insurance - Specialty': '특종보험', 'Insurance Brokers': '보험중개', 'Mortgage Finance': '모기지금융',
    'Shell Companies': '스팩(SPAC)',
    # Healthcare
    'Biotechnology': '바이오', 'Diagnostics & Research': '진단·연구', 'Drug Manufacturers - General': '제약',
    'Drug Manufacturers - Specialty & Generic': '특수·제네릭 제약', 'Health Information Services': '헬스케어 IT',
    'Healthcare Plans': '건강보험', 'Medical Care Facilities': '의료기관', 'Medical Devices': '의료기기',
    'Medical Distribution': '의약품 유통', 'Medical Instruments & Supplies': '의료용품', 'Pharmaceutical Retailers': '약국',
    # Industrials
    'Aerospace & Defense': '항공우주·방산', 'Airlines': '항공사', 'Airports & Air Services': '공항·항공서비스',
    'Building Products & Equipment': '건축자재·설비', 'Business Equipment & Supplies': '사무기기',
    'Conglomerates': '복합기업', 'Consulting Services': '컨설팅', 'Electrical Equipment & Parts': '전기장비',
    'Engineering & Construction': '건설·엔지니어링', 'Farm & Heavy Construction Machinery': '건설·농기계',
    'Industrial Distribution': '산업재 유통', 'Infrastructure Operations': '인프라 운영', 'Integrated Freight & Logistics': '물류',
    'Marine Shipping': '해운', 'Metal Fabrication': '금속가공', 'Pollution & Treatment Controls': '환경설비',
    'Railroads': '철도', 'Rental & Leasing Services': '렌탈·리스', 'Security & Protection Services': '보안서비스',
    'Specialty Business Services': '전문 비즈니스서비스', 'Specialty Industrial Machinery': '산업기계',
    'Staffing & Employment Services': '인력서비스', 'Tools & Accessories': '공구', 'Trucking': '트럭운송',
    'Waste Management': '폐기물처리', 'Shipbuilding': '조선',
    # Real Estate
    'Real Estate - Development': '부동산 개발', 'Real Estate - Diversified': '종합부동산', 'Real Estate Services': '부동산 서비스',
    'REIT - Diversified': '리츠(복합)', 'REIT - Healthcare Facilities': '리츠(헬스케어)', 'REIT - Hotel & Motel': '리츠(호텔)',
    'REIT - Industrial': '리츠(물류)', 'REIT - Mortgage': '리츠(모기지)', 'REIT - Office': '리츠(오피스)',
    'REIT - Residential': '리츠(주거)', 'REIT - Retail': '리츠(리테일)', 'REIT - Specialty': '리츠(특수)',
    # Technology
    'Communication Equipment': '통신장비', 'Computer Hardware': '컴퓨터 하드웨어', 'Consumer Electronics': '가전·전자기기',
    'Electronic Components': '전자부품', 'Electronics & Computer Distribution': '전자제품 유통',
    'Information Technology Services': 'IT서비스', 'Scientific & Technical Instruments': '정밀기기',
    'Semiconductor Equipment & Materials': '반도체 장비·소재', 'Semiconductors': '반도체',
    'Software - Application': '응용 소프트웨어', 'Software - Infrastructure': '인프라 소프트웨어', 'Solar': '태양광',
    # Utilities
    'Utilities - Diversified': '종합 유틸리티', 'Utilities - Independent Power Producers': '독립발전',
    'Utilities - Regulated Electric': '전력', 'Utilities - Regulated Gas': '가스', 'Utilities - Regulated Water': '수도',
    'Utilities - Renewable': '신재생에너지',
}
