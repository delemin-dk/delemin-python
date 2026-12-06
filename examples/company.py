"""python examples/company.py   (DELEMIN_API_KEY=dlm_… in the environment)"""

from delemin import Delemin, DeleminError

with Delemin() as delemin:  # reads DELEMIN_API_KEY
    try:
        for hit in delemin.search_companies("Novo Nordisk", limit=5)["data"].get("results", []):
            print(hit.get("cvr"), hit.get("name"))

        company, info = delemin.call_with_response("get_company", cvr="24256790")
        print(company["data"].get("name"), f"– {info.credits} credits, {info.remaining} calls left this month")

        for s in delemin.get_financials("24256790")["data"].get("statements", []):
            print(s.get("period_end"), s.get("items", {}).get("gross_profit"))
    except DeleminError as e:
        print(e.status, e.code, e.message)
