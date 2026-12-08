// 서버 없이 core.js를 돌리는 VM 하네스가 쓰는 **기준정보 픽스처**.
//
// core.js는 연구소 목록 · 비용계정 정의 · 시트 구성을 코드에 들고 있지 않고 서버에서 받는다.
// **네트워크가 없는 하네스**에서는 그대로 두면 연구소 탭도 계정 행도 비어서 업로드 파싱 · 수식
// 대조가 전부 빈 결과를 낸다. 그래서 하네스가 "서버가 줬을 값"을 직접 꽂는다 — 모양은 실제 응답과 같다:
//   LABS:      GET /api/v1/overseas/labs                                  (LabOut)
//   CATS:      GET /api/v1/common-codes?group_code=OVERSEAS_CATEGORY
//   SHEETS:    GET /api/v1/common-codes?group_code=OVERSEAS_SHEET_TYPE
//   LAB_SHEETS:GET /api/v1/overseas/lab-sheets                            (LabSheetOut)
//
// **이 파일은 손으로 고치지 않는다.** 값의 원본은 app/db/seed.py(OVERSEAS_LABS ·
// OVERSEAS_CATEGORY_CODES · OVERSEAS_SHEET_TYPE_CODES · OVERSEAS_LAB_SHEETS)이고,
// 어긋나면 test_ref_fixture.py가 그 자리를 찍어서 깨진다.
export const LABS = [
 {
  "pk": "SARC:CPU",
  "lab_code": "SARC",
  "part_code": "CPU",
  "name": "SARC+ACL · CPU",
  "lab_name": "SARC+ACL",
  "part_name": "CPU",
  "sort_order": 10,
  "currency": "USD",
  "is_active": true
 },
 {
  "pk": "SARC:GPU",
  "lab_code": "SARC",
  "part_code": "GPU",
  "name": "SARC+ACL · GPU (ACL)",
  "lab_name": "SARC+ACL",
  "part_name": "GPU (ACL)",
  "sort_order": 10,
  "currency": "USD",
  "is_active": true
 },
 {
  "pk": "SARC:TOTAL",
  "lab_code": "SARC",
  "part_code": "TOTAL",
  "name": "SARC+ACL · 총계",
  "lab_name": "SARC+ACL",
  "part_name": "총계",
  "sort_order": 10,
  "currency": "USD",
  "is_active": true
 },
 {
  "pk": "DSRA",
  "lab_code": "DSRA",
  "part_code": null,
  "name": "DSRA",
  "lab_name": "DSRA",
  "part_name": null,
  "sort_order": 20,
  "currency": "USD",
  "is_active": true
 },
 {
  "pk": "SIRC",
  "lab_code": "SIRC",
  "part_code": null,
  "name": "SIRC",
  "lab_name": "SIRC",
  "part_name": null,
  "sort_order": 30,
  "currency": "ILS",
  "is_active": true
 },
 {
  "pk": "SSIR",
  "lab_code": "SSIR",
  "part_code": null,
  "name": "SSIR",
  "lab_name": "SSIR",
  "part_name": null,
  "sort_order": 40,
  "currency": "INR",
  "is_active": true
 },
 {
  "pk": "SCSC",
  "lab_code": "SCSC",
  "part_code": null,
  "name": "SCSC",
  "lab_name": "SCSC",
  "part_name": null,
  "sort_order": 50,
  "currency": "GBP",
  "is_active": true
 },
 {
  "pk": "SSCR",
  "lab_code": "SSCR",
  "part_code": null,
  "name": "SSCR",
  "lab_name": "SSCR",
  "part_name": null,
  "sort_order": 60,
  "currency": "CNY",
  "is_active": true
 },
 {
  "pk": "TDC",
  "lab_code": "TDC",
  "part_code": null,
  "name": "TDC",
  "lab_name": "TDC",
  "part_name": null,
  "sort_order": 70,
  "currency": "USD",
  "is_active": true
 },
 {
  "pk": "DSRJ",
  "lab_code": "DSRJ",
  "part_code": null,
  "name": "DSRJ",
  "lab_name": "DSRJ",
  "part_name": null,
  "sort_order": 80,
  "currency": "JPY",
  "is_active": true
 },
 {
  "pk": "SRPOL",
  "lab_code": "SRPOL",
  "part_code": null,
  "name": "SRPOL",
  "lab_name": "SRPOL",
  "part_name": null,
  "sort_order": 90,
  "currency": "PLN",
  "is_active": true
 },
 {
  "pk": "SRR",
  "lab_code": "SRR",
  "part_code": null,
  "name": "SRR",
  "lab_name": "SRR",
  "part_name": null,
  "sort_order": 100,
  "currency": "RUB",
  "is_active": true
 },
 {
  "pk": "CP",
  "lab_code": "CP",
  "part_code": null,
  "name": "CP",
  "lab_name": "CP",
  "part_name": null,
  "sort_order": 110,
  "currency": "ILS",
  "is_active": true
 },
 {
  "pk": "SRCX",
  "lab_code": "SRCX",
  "part_code": null,
  "name": "SRCX",
  "lab_name": "SRCX",
  "part_name": null,
  "sort_order": 120,
  "currency": "CNY",
  "is_active": true
 }
];

export const CATS = [
 {
  "group_code": "OVERSEAS_CATEGORY",
  "code": "hc",
  "name": "인력",
  "description": "Headcount",
  "parent_code": null,
  "sort_order": 10,
  "is_active": true
 },
 {
  "group_code": "OVERSEAS_CATEGORY",
  "code": "A",
  "name": "개발비",
  "description": "Development Expense (A)",
  "parent_code": null,
  "sort_order": 20,
  "is_active": true
 },
 {
  "group_code": "OVERSEAS_CATEGORY",
  "code": "hr",
  "name": "인원성경비",
  "description": "HR related",
  "parent_code": "A",
  "sort_order": 30,
  "is_active": true
 },
 {
  "group_code": "OVERSEAS_CATEGORY",
  "code": "labor",
  "name": "인건비",
  "description": "Labor Cost",
  "parent_code": "hr",
  "sort_order": 40,
  "is_active": true
 },
 {
  "group_code": "OVERSEAS_CATEGORY",
  "code": "sal",
  "name": "급여",
  "description": "Salaries & Wages",
  "parent_code": "labor",
  "sort_order": 50,
  "is_active": true
 },
 {
  "group_code": "OVERSEAS_CATEGORY",
  "code": "bonus",
  "name": "상여",
  "description": "Bonus (MBO etc)",
  "parent_code": "labor",
  "sort_order": 60,
  "is_active": true
 },
 {
  "group_code": "OVERSEAS_CATEGORY",
  "code": "welf",
  "name": "복리후생",
  "description": "Welfare, Health Insurance",
  "parent_code": "labor",
  "sort_order": 70,
  "is_active": true
 },
 {
  "group_code": "OVERSEAS_CATEGORY",
  "code": "edu",
  "name": "교육훈련비",
  "description": "Education & Training Exp",
  "parent_code": "hr",
  "sort_order": 80,
  "is_active": true
 },
 {
  "group_code": "OVERSEAS_CATEGORY",
  "code": "travel",
  "name": "출장비",
  "description": "Travel Exp",
  "parent_code": "hr",
  "sort_order": 90,
  "is_active": true
 },
 {
  "group_code": "OVERSEAS_CATEGORY",
  "code": "asset",
  "name": "자산성경비",
  "description": "Asset related Exp",
  "parent_code": "A",
  "sort_order": 100,
  "is_active": true
 },
 {
  "group_code": "OVERSEAS_CATEGORY",
  "code": "dep",
  "name": "감가상각비",
  "description": "Depreciation Exp",
  "parent_code": "asset",
  "sort_order": 110,
  "is_active": true
 },
 {
  "group_code": "OVERSEAS_CATEGORY",
  "code": "amort",
  "name": "무형자산상각",
  "description": "Amortization Exp",
  "parent_code": "asset",
  "sort_order": 120,
  "is_active": true
 },
 {
  "group_code": "OVERSEAS_CATEGORY",
  "code": "rent",
  "name": "임차료",
  "description": "Rent Exp",
  "parent_code": "asset",
  "sort_order": 130,
  "is_active": true
 },
 {
  "group_code": "OVERSEAS_CATEGORY",
  "code": "repair",
  "name": "수선비",
  "description": "Repair & Maintenance Exp",
  "parent_code": "asset",
  "sort_order": 140,
  "is_active": true
 },
 {
  "group_code": "OVERSEAS_CATEGORY",
  "code": "ins",
  "name": "보험료",
  "description": "Insurance Exp",
  "parent_code": "asset",
  "sort_order": 150,
  "is_active": true
 },
 {
  "group_code": "OVERSEAS_CATEGORY",
  "code": "direct",
  "name": "직접개발비",
  "description": "Direct R&D Exp",
  "parent_code": "A",
  "sort_order": 160,
  "is_active": true
 },
 {
  "group_code": "OVERSEAS_CATEGORY",
  "code": "supp",
  "name": "개발소모품비",
  "description": "Product Supplies Exp",
  "parent_code": "direct",
  "sort_order": 170,
  "is_active": true
 },
 {
  "group_code": "OVERSEAS_CATEGORY",
  "code": "test",
  "name": "인증테스트비",
  "description": "Test Exp",
  "parent_code": "direct",
  "sort_order": 180,
  "is_active": true
 },
 {
  "group_code": "OVERSEAS_CATEGORY",
  "code": "ord",
  "name": "경상연구비",
  "description": "Ordinary R&D Exp",
  "parent_code": "direct",
  "sort_order": 190,
  "is_active": true
 },
 {
  "group_code": "OVERSEAS_CATEGORY",
  "code": "gen",
  "name": "일반운영비",
  "description": "General Operation Exp",
  "parent_code": "A",
  "sort_order": 200,
  "is_active": true
 },
 {
  "group_code": "OVERSEAS_CATEGORY",
  "code": "comm",
  "name": "지급수수료",
  "description": "Commission & Service Exp",
  "parent_code": "gen",
  "sort_order": 210,
  "is_active": true
 },
 {
  "group_code": "OVERSEAS_CATEGORY",
  "code": "it",
  "name": "전산비",
  "description": "IT Expense",
  "parent_code": "gen",
  "sort_order": 220,
  "is_active": true
 },
 {
  "group_code": "OVERSEAS_CATEGORY",
  "code": "cons",
  "name": "일반소모품",
  "description": "Consumable Supplies Expense",
  "parent_code": "gen",
  "sort_order": 230,
  "is_active": true
 },
 {
  "group_code": "OVERSEAS_CATEGORY",
  "code": "util",
  "name": "수도광열비",
  "description": "Light&Fuel Exp",
  "parent_code": "gen",
  "sort_order": 240,
  "is_active": true
 },
 {
  "group_code": "OVERSEAS_CATEGORY",
  "code": "car",
  "name": "차량유지비",
  "description": "Car R&M Exp",
  "parent_code": "gen",
  "sort_order": 250,
  "is_active": true
 },
 {
  "group_code": "OVERSEAS_CATEGORY",
  "code": "tel",
  "name": "통신비",
  "description": "Telecom Exp",
  "parent_code": "gen",
  "sort_order": 260,
  "is_active": true
 },
 {
  "group_code": "OVERSEAS_CATEGORY",
  "code": "pub",
  "name": "도서인쇄비",
  "description": "Publishing Exp",
  "parent_code": "gen",
  "sort_order": 270,
  "is_active": true
 },
 {
  "group_code": "OVERSEAS_CATEGORY",
  "code": "oth",
  "name": "잡비",
  "description": "others",
  "parent_code": "gen",
  "sort_order": 280,
  "is_active": true
 },
 {
  "group_code": "OVERSEAS_CATEGORY",
  "code": "mgr",
  "name": "통제성경비",
  "description": "Managerial Exp",
  "parent_code": "A",
  "sort_order": 290,
  "is_active": true
 },
 {
  "group_code": "OVERSEAS_CATEGORY",
  "code": "conv",
  "name": "회의비",
  "description": "Convention Exp",
  "parent_code": "mgr",
  "sort_order": 300,
  "is_active": true
 },
 {
  "group_code": "OVERSEAS_CATEGORY",
  "code": "event",
  "name": "행사비",
  "description": "Event Exp",
  "parent_code": "mgr",
  "sort_order": 310,
  "is_active": true
 },
 {
  "group_code": "OVERSEAS_CATEGORY",
  "code": "social",
  "name": "교제비",
  "description": "Social Exp",
  "parent_code": "mgr",
  "sort_order": 320,
  "is_active": true
 },
 {
  "group_code": "OVERSEAS_CATEGORY",
  "code": "misc",
  "name": "기타경비",
  "description": "Misc.",
  "parent_code": "A",
  "sort_order": 330,
  "is_active": true
 },
 {
  "group_code": "OVERSEAS_CATEGORY",
  "code": "tax",
  "name": "조세공과",
  "description": "Taxes and Duties",
  "parent_code": "A",
  "sort_order": 340,
  "is_active": true
 },
 {
  "group_code": "OVERSEAS_CATEGORY",
  "code": "nonop",
  "name": "영업외수지",
  "description": "Non-operational",
  "parent_code": "A",
  "sort_order": 350,
  "is_active": true
 },
 {
  "group_code": "OVERSEAS_CATEGORY",
  "code": "itx",
  "name": "IT 관련 비용",
  "description": "IT Expenses",
  "parent_code": null,
  "sort_order": 360,
  "is_active": true
 },
 {
  "group_code": "OVERSEAS_CATEGORY",
  "code": "eda",
  "name": "EDA Tool",
  "description": "EDA Tool",
  "parent_code": "itx",
  "sort_order": 370,
  "is_active": true
 },
 {
  "group_code": "OVERSEAS_CATEGORY",
  "code": "emu",
  "name": "Emulator",
  "description": "Emulator",
  "parent_code": "itx",
  "sort_order": 380,
  "is_active": true
 },
 {
  "group_code": "OVERSEAS_CATEGORY",
  "code": "swl",
  "name": "SW/License구매",
  "description": "SW/License Purchase",
  "parent_code": "itx",
  "sort_order": 390,
  "is_active": true
 },
 {
  "group_code": "OVERSEAS_CATEGORY",
  "code": "svr",
  "name": "SVR/Storage임대",
  "description": "Rent for SVR/Storage",
  "parent_code": "itx",
  "sort_order": 400,
  "is_active": true
 },
 {
  "group_code": "OVERSEAS_CATEGORY",
  "code": "itoth",
  "name": "기타(IT)",
  "description": "Other IT Expenses",
  "parent_code": "itx",
  "sort_order": 410,
  "is_active": true
 },
 {
  "group_code": "OVERSEAS_CATEGORY",
  "code": "outx",
  "name": "외주용역비",
  "description": "Outsourcing Expense(Only for R&D)",
  "parent_code": null,
  "sort_order": 420,
  "is_active": true
 },
 {
  "group_code": "OVERSEAS_CATEGORY",
  "code": "outs",
  "name": "외주용역(업체 목록)",
  "description": "Outsourcing Expense - Vendor List",
  "parent_code": "outx",
  "sort_order": 425,
  "is_active": true
 }
];

export const SHEETS = [
 {
  "group_code": "OVERSEAS_SHEET_TYPE",
  "code": "cost",
  "name": "비용",
  "description": null,
  "parent_code": null,
  "sort_order": 10,
  "is_active": true
 },
 {
  "group_code": "OVERSEAS_SHEET_TYPE",
  "code": "variance",
  "name": "증감분석",
  "description": null,
  "parent_code": null,
  "sort_order": 20,
  "is_active": true
 },
 {
  "group_code": "OVERSEAS_SHEET_TYPE",
  "code": "vendor",
  "name": "외주용역비 내역",
  "description": null,
  "parent_code": null,
  "sort_order": 30,
  "is_active": true
 }
];

export const LAB_SHEETS = [
 {
  "lab_code": "SARC",
  "sheet_key": "cost",
  "name": "비용",
  "sheet_order": 10
 },
 {
  "lab_code": "SARC",
  "sheet_key": "variance",
  "name": "증감분석",
  "sheet_order": 20
 },
 {
  "lab_code": "SARC",
  "sheet_key": "vendor",
  "name": "외주용역비 내역",
  "sheet_order": 30
 },
 {
  "lab_code": "DSRA",
  "sheet_key": "cost",
  "name": "비용",
  "sheet_order": 10
 },
 {
  "lab_code": "DSRA",
  "sheet_key": "variance",
  "name": "증감분석",
  "sheet_order": 20
 },
 {
  "lab_code": "DSRA",
  "sheet_key": "vendor",
  "name": "외주용역비 내역",
  "sheet_order": 30
 },
 {
  "lab_code": "SIRC",
  "sheet_key": "cost",
  "name": "비용",
  "sheet_order": 10
 },
 {
  "lab_code": "SIRC",
  "sheet_key": "variance",
  "name": "증감분석",
  "sheet_order": 20
 },
 {
  "lab_code": "SIRC",
  "sheet_key": "vendor",
  "name": "외주용역비 내역",
  "sheet_order": 30
 },
 {
  "lab_code": "SSIR",
  "sheet_key": "cost",
  "name": "비용",
  "sheet_order": 10
 },
 {
  "lab_code": "SSIR",
  "sheet_key": "variance",
  "name": "증감분석",
  "sheet_order": 20
 },
 {
  "lab_code": "SSIR",
  "sheet_key": "vendor",
  "name": "외주용역비 내역",
  "sheet_order": 30
 },
 {
  "lab_code": "SCSC",
  "sheet_key": "cost",
  "name": "비용",
  "sheet_order": 10
 },
 {
  "lab_code": "SCSC",
  "sheet_key": "variance",
  "name": "증감분석",
  "sheet_order": 20
 },
 {
  "lab_code": "SCSC",
  "sheet_key": "vendor",
  "name": "외주용역비 내역",
  "sheet_order": 30
 },
 {
  "lab_code": "SSCR",
  "sheet_key": "cost",
  "name": "비용",
  "sheet_order": 10
 },
 {
  "lab_code": "SSCR",
  "sheet_key": "variance",
  "name": "증감분석",
  "sheet_order": 20
 },
 {
  "lab_code": "SSCR",
  "sheet_key": "vendor",
  "name": "외주용역비 내역",
  "sheet_order": 30
 },
 {
  "lab_code": "TDC",
  "sheet_key": "cost",
  "name": "비용",
  "sheet_order": 10
 },
 {
  "lab_code": "TDC",
  "sheet_key": "variance",
  "name": "증감분석",
  "sheet_order": 20
 },
 {
  "lab_code": "TDC",
  "sheet_key": "vendor",
  "name": "외주용역비 내역",
  "sheet_order": 30
 },
 {
  "lab_code": "DSRJ",
  "sheet_key": "cost",
  "name": "비용",
  "sheet_order": 10
 },
 {
  "lab_code": "DSRJ",
  "sheet_key": "variance",
  "name": "증감분석",
  "sheet_order": 20
 },
 {
  "lab_code": "DSRJ",
  "sheet_key": "vendor",
  "name": "외주용역비 내역",
  "sheet_order": 30
 },
 {
  "lab_code": "SRPOL",
  "sheet_key": "cost",
  "name": "비용",
  "sheet_order": 10
 },
 {
  "lab_code": "SRPOL",
  "sheet_key": "variance",
  "name": "증감분석",
  "sheet_order": 20
 },
 {
  "lab_code": "SRPOL",
  "sheet_key": "vendor",
  "name": "외주용역비 내역",
  "sheet_order": 30
 },
 {
  "lab_code": "SRR",
  "sheet_key": "cost",
  "name": "비용",
  "sheet_order": 10
 },
 {
  "lab_code": "SRR",
  "sheet_key": "variance",
  "name": "증감분석",
  "sheet_order": 20
 },
 {
  "lab_code": "SRR",
  "sheet_key": "vendor",
  "name": "외주용역비 내역",
  "sheet_order": 30
 },
 {
  "lab_code": "CP",
  "sheet_key": "cost",
  "name": "비용",
  "sheet_order": 10
 },
 {
  "lab_code": "CP",
  "sheet_key": "variance",
  "name": "증감분석",
  "sheet_order": 20
 },
 {
  "lab_code": "CP",
  "sheet_key": "vendor",
  "name": "외주용역비 내역",
  "sheet_order": 30
 },
 {
  "lab_code": "SRCX",
  "sheet_key": "cost",
  "name": "비용",
  "sheet_order": 10
 },
 {
  "lab_code": "SRCX",
  "sheet_key": "variance",
  "name": "증감분석",
  "sheet_order": 20
 },
 {
  "lab_code": "SRCX",
  "sheet_key": "vendor",
  "name": "외주용역비 내역",
  "sheet_order": 30
 }
];
