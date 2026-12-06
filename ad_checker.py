import requests
import json
import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from requests.exceptions import SSLError
import rate_limiter
import re
from dateutil import parser

# Počet paralelných HTTP kontrol URL v rámci jedného účtu
URL_CHECK_WORKERS = 16

# Nastavenie logovania
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')

# Meta API Verzia
API_VERSION = "v24.0"

class MetaSession:
    """Wrapper pre requests.Session s automatickým spracovaním Meta API hlavičiek."""
    def __init__(self):
        self.session = requests.Session()
        self.last_usage = {}

    def get(self, url, **kwargs):
        # Ak máme globálne nastavenú pauzu, počkáme
        rate_limiter.wait_if_needed()
        
        # --- APPCRET PROOF INJECTION (Phase 8 Compliance) ---
        params = kwargs.get("params", {})
        token = params.get("access_token")
        if token:
            from security import generate_appsecret_proof
            import os
            secret = os.getenv("FACEBOOK_APP_SECRET")
            if secret:
                proof = generate_appsecret_proof(token, secret)
                if proof:
                    params["appsecret_proof"] = proof
                    kwargs["params"] = params
        # ----------------------------------------------------
        
        r = self.session.get(url, **kwargs)
        self._update_usage(r)
        return r

    def _update_usage(self, response):
        """Vytiahne vyťaženie API z hlavičiek a zapíše do globálneho rate limitera."""
        usage = response.headers.get("X-Business-Use-Case-Usage")
        if usage:
            try:
                parsed = json.loads(usage)
                for acct_id, metrics in parsed.items():
                    if metrics:
                        max_val = max([m.get("call_count", 0) for m in metrics] + 
                                     [m.get("total_cputime", 0) for m in metrics] + 
                                     [m.get("total_time", 0) for m in metrics])
                        self.last_usage[acct_id] = max_val
                        
                        # Zapíšeme vyťaženie do globálneho Redisu (aby o tom vedeli všetci)
                        rate_limiter.set_pacing_delay(max_val)
                        
                        if max_val > 80:
                            logging.warning(f"Meta API Usage for {acct_id} is high: {max_val}%")
            except Exception as e:
                logging.debug(f"Could not parse usage header: {e}")

def get_ad_account_name(meta_session, acct_id, access_token):
    """Získa názov reklamného účtu."""
    try:
        r = meta_session.get(
            f"https://graph.facebook.com/{API_VERSION}/{acct_id}",
            params={"fields": "name", "access_token": access_token}
        )
        r.raise_for_status()
        return r.json().get("name", "Unknown Account")
    except Exception as e:
        logging.error(f"Error fetching name for {acct_id}: {e}")
        return "Unknown Account"



def fetch_all_ad_ids(meta_session, account_id, access_token):
    """
    Stiahne IBA ID a názvy všetkých reklám účtu.
    """
    all_ads = []
    url = f"https://graph.facebook.com/{API_VERSION}/{account_id}/ads"
    statuses = ["ACTIVE", "PAUSED", "ARCHIVED", "DELETED"]
    filter_json = json.dumps([{"field": "effective_status", "operator": "IN", "value": statuses}])
    
    params = {
        "fields": "id,name,campaign{id,name}",
        "filtering": filter_json,
        "limit": 500,
        "access_token": access_token
    }

    try:
        while url:
            r = meta_session.get(url, params=params)
            if r.status_code != 200:
                logging.error(f"ADS ID API Error: {r.status_code} - {r.text}")
                break
                
            data = r.json()
            all_ads.extend(data.get("data", []))
            url = data.get("paging", {}).get("next")
            params = {} 
            
        return all_ads
    except Exception as e:
        logging.error(f"Exception in fetch_all_ad_ids: {e}")
        return []

def fetch_ads_details_batch(meta_session, ad_ids, access_token):
    """
    Stiahne PLNÉ detaily pre zoznam ID v jednej dávke.
    """
    if not ad_ids:
        return {}
        
    creative_fields = (
        "id,call_to_action{value{link}},"
        "object_story_spec{"
            "link_data{link,child_attachments{link,call_to_action{value{link}}}},"
            "template_data{link},"
            "video_data{call_to_action{value{link}}}"
        "},"
        "asset_feed_spec{link_urls{website_url}}"
    )
    
    params = {
        "ids": ",".join(ad_ids),
        "fields": f"id,name,campaign{{name}},creative{{{creative_fields}}}",
        "access_token": access_token
    }
    
    try:
        r = meta_session.get(f"https://graph.facebook.com/{API_VERSION}/", params=params)
        if r.status_code != 200:
            logging.error(f"Batch Details Error: {r.status_code} - {r.text}")
            return {}
        
        data = r.json()
        
        # Log missing IDs for debugging
        if len(data) < len(ad_ids):
            missing = set(ad_ids) - set(data.keys())
            logging.warning(f"Batch returned {len(data)}/{len(ad_ids)} ads. Missing: {missing}")
            
        return data
    except Exception as e:
        logging.error(f"Exception in fetch_ads_details_batch: {e}")
        return {}

def collect_urls(obj):
    """Rekurzívne vytiahne všetky URL z objektu."""
    out = []
    if isinstance(obj, dict):
        for v in obj.values():
            if isinstance(v, str) and v.startswith(("http://", "https://")):
                out.append(v)
            elif isinstance(v, (dict, list)):
                out += collect_urls(v)
    elif isinstance(obj, list):
        for i in obj:
            out += collect_urls(i)
    return out

def extract_links_from_ad(ad):
    """Extrahuje linky z rôznych formátov reklám."""
    links = []
    
    # Ad-level link
    if ad.get("link_url"):
        links.append(ad["link_url"])

    creative = ad.get("creative", {})
    if not creative:
        # Vraciame link_url ak existuje aj bez kreatívy
        return list(dict.fromkeys(links))
        
    # --- Check for Dynamic Creative (Asset Feed) ---
    # Ak existuje asset_feed_spec s linkami, ignorujeme hlavný call_to_action,
    # pretože ten často obsahuje "mŕtve" URL z pôvodného nastavenia.
    afs = creative.get("asset_feed_spec", {})
    has_dynamic_links = False
    
    if isinstance(afs, dict):
        lug = afs.get("link_urls", {})
        if isinstance(lug, dict):
            if lug.get("website_url"):
                links.append(lug["website_url"])
                has_dynamic_links = True
            else:
                for val in lug.values():
                    if isinstance(val, dict) and val.get("website_url"):
                        links.append(val["website_url"])
                        has_dynamic_links = True
        elif isinstance(lug, list):
            for item in lug:
                if isinstance(item, dict) and item.get("website_url"):
                    links.append(item["website_url"])
                    has_dynamic_links = True
    
    # CRITICAL FIX: Ak sme našli dynamické linky, VERÍME im a ignorujeme všetko ostatné (CTA, Object Store, Backup).
    # Inak by sme cez "collect_urls" vytiahli aj starú (ghost) URL z root CTA.
    # CRITICAL FIX: Ak sme našli dynamické linky, VERÍME im a ignorujeme všetko ostatné (CTA, Object Store, Backup).
    # Ale stále ich musíme poslať cez validátor na konci funkcie!
    if has_dynamic_links:
        links = list(dict.fromkeys(links))
        # Nepoužijeme return, ale necháme prejsť na validáciu nižšie
    else:
        # CTA link (Only if NO dynamic links found)
        cta = creative.get("call_to_action", {}).get("value", {})
        if isinstance(cta, dict) and cta.get("link"):
            links.append(cta["link"])
        
    # object_story_spec
    oss = creative.get("object_story_spec", {})
    if isinstance(oss, dict):
        ld = oss.get("link_data", {})
        if isinstance(ld, dict):
            if ld.get("link"):
                links.append(ld["link"])
            
            # Carousel cards
            for card in ld.get("child_attachments", []):
                if card.get("link"):
                    links.append(card["link"])
                sub_cta = card.get("call_to_action", {}).get("value", {})
                if isinstance(sub_cta, dict) and sub_cta.get("link"):
                    links.append(sub_cta["link"])
            
        # template_data
        td = oss.get("template_data", {})
        if isinstance(td, dict) and td.get("link"):
            links.append(td["link"])
            
        # video_data
        vd = oss.get("video_data", {})
        if isinstance(vd, dict):
            vcta = vd.get("call_to_action", {}).get("value", {})
            if isinstance(vcta, dict) and vcta.get("link"):
                links.append(vcta["link"])
                    
    # Záloha: vytiahnuť čokoľvek čo vyzerá ako URL
    links += collect_urls(creative)
    
    # Odstránenie duplicít a normalizácia
    # Validácia formátu (Filter pre zlepené URL)
    # Ak URL obsahuje "http://" alebo "https://" uprostred reťazca (bez separátora ako ?url=), je to zlepenec.
    # Regex: [^/?#=&] znamená akýkoľvek znak OKREM bežných separátorov.
    # Teda zachytí "slovohttps", "0https", " https", "-https", ale nezachytí "=https", "/https", "?https".
    malformed_pattern = re.compile(r"[^/?#=&]https?://", re.IGNORECASE)

    clean_links = []
    for l in links:
        if isinstance(l, str) and l.startswith("http"):
            # Check for malformed concatenation
            if malformed_pattern.search(l):
                logging.warning(f"Skipping malformed URL (concatenation detected): {l[:50]}...")
                continue
                
            clean_links.append(l)
            
    return list(dict.fromkeys(clean_links))

from requests.adapters import HTTPAdapter
from requests.packages.urllib3.util.retry import Retry

def get_retry_session():
    """Vytvorí session s automatickým opakovaním pri chybách pripojenia."""
    session = requests.Session()
    # Retry strategy: 1 attempt (total=1) to keep it fast.
    # We want to avoid "stuck" checks.
    retry_strategy = Retry(
        total=1,
        backoff_factor=0.5,
        status_forcelist=[500, 502, 503, 504],
        allowed_methods=["HEAD", "GET", "OPTIONS"],
        # Return the final response after the retry instead of raising RetryError,
        # otherwise a persistent 503 is reported as a generic error and never alerted.
        raise_on_status=False,
    )
    adapter = HTTPAdapter(max_retries=retry_strategy)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session

def check_url_health(url, session=None):
    """Skontroluje dostupnosť URL pomocou session (ak je dostupná)."""
    try:
        headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36',
            'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8',
            'Accept-Language': 'en-US,en;q=0.9,sk;q=0.8',
            'Accept-Encoding': 'gzip, deflate, br',
            'Connection': 'keep-alive',
            'Upgrade-Insecure-Requests': '1',
            'Sec-Fetch-Dest': 'document',
            'Sec-Fetch-Mode': 'navigate',
            'Sec-Fetch-Site': 'none',
            'Sec-Fetch-User': '?1',
            'Cache-Control': 'max-age=0'
        }
        
        # Ak mame session, pouzijeme ju (pre keep-alive a retries), inak obycajny requests
        req_func = session.get if session else requests.get
        
        # Reduced timeout to 10s (prev 20s) to prevent "stuck" checks on slow/blocking sites
        r = req_func(url, timeout=10, allow_redirects=True, headers=headers)
        return r.status_code, r.reason
    except SSLError:
        return "SSL_ERROR", "SSL Certificate Error"
    except requests.exceptions.ConnectionError:
        return "CONNECTION_ERROR", "Web Unavailable"
    except requests.exceptions.Timeout:
        return "TIMEOUT", "Request Timed Out"
    except Exception as e:
        return "OTHER_ERROR", "Server Error/Unreachable"

def fetch_active_ads_by_status(meta_session, account_id, access_token):
    """
    Stiahne ID reklám, ktoré majú effective_status='ACTIVE'.
    Ignoruje insights (kliky).
    Navyše filtruje "Completed" kampane podľa stop_time/end_time.
    """
    active_ids = []
    url = f"https://graph.facebook.com/{API_VERSION}/{account_id}/ads"
    # Filter pre ACTIVE status only
    # Note: effective_status zohladnuje aj status kampane a adsetu (CAMPAIGN_PAUSED, ADSET_PAUSED atd).
    # Takze ak hladame len ['ACTIVE'], najdeme len tie co skutocne bezia.
    filter_json = json.dumps([{"field": "effective_status", "operator": "IN", "value": ["ACTIVE"]}])
    
    # Requestujeme aj stop_time a end_time pre kontrolu expirácie
    params = {
        "fields": "id,name,campaign{stop_time},adset{end_time},ad_schedule_end_time",
        "filtering": filter_json,
        "limit": 500,
        "access_token": access_token
    }

    try:
        now_utc = datetime.now(timezone.utc)
        
        while url:
            r = meta_session.get(url, params=params)
            if r.status_code != 200:
                logging.error(f"ADS STATUS API Error: {r.status_code} - {r.text}")
                break
                
            data = r.json()
            for item in data.get("data", []):
                # Check Expiration (Time-Based Filtering)
                is_expired = False
                
                # A) Campaign Stop Time
                camp_stop = item.get("campaign", {}).get("stop_time")
                if camp_stop:
                    try:
                        dt = parser.parse(camp_stop)
                        if dt.tzinfo is None:
                             dt = dt.replace(tzinfo=timezone.utc) # Assume UTC if naive (though api usually sends offset)
                        else:
                             dt = dt.astimezone(timezone.utc) # Normalize to UTC
                             
                        if dt < now_utc:
                            is_expired = True
                    except Exception as e:
                        logging.warning(f"Date parse error (campaign): {camp_stop} - {e}")

                # B) AdSet End Time
                # Usually AdSet end_time is what matters for the ad delivery.
                adset_end = item.get("adset", {}).get("end_time")
                if not is_expired and adset_end:
                    try:
                        dt = parser.parse(adset_end)
                        if dt.tzinfo is None:
                             dt = dt.replace(tzinfo=timezone.utc)
                        else:
                             dt = dt.astimezone(timezone.utc)
                             
                        if dt < now_utc:
                            is_expired = True
                    except Exception as e:
                        logging.warning(f"Date parse error (adset): {adset_end} - {e}")
                
                # C) Ad Schedule End Time (Specific for Advantage+ / individual ads)
                # FOUND VIA DEBUGGING: specific ad-level override
                ad_end = item.get("ad_schedule_end_time")
                if not is_expired and ad_end:
                    try:
                        dt = parser.parse(ad_end)
                        if dt.tzinfo is None:
                             dt = dt.replace(tzinfo=timezone.utc)
                        else:
                             dt = dt.astimezone(timezone.utc)
                             
                        if dt < now_utc:
                            is_expired = True
                            logging.info(f"Skipping Expired Ad {item.get('id')} (Ad Schedule: {ad_end})")
                    except Exception as e:
                        logging.warning(f"Date parse error (ad_schedule): {ad_end} - {e}")
                
                if not is_expired:
                    active_ids.append(item["id"])
            
            url = data.get("paging", {}).get("next")
            params = {} 
            
        return active_ids
    except Exception as e:
        logging.error(f"Exception in fetch_active_ads_by_status: {e}")
        return []

def check_ad_account(account_id, access_token, check_strategy="INSIGHTS"):
    """
    Hlavná funkcia pre kontrolu účtu. 
    check_strategy: 
    - "STATUS" (default): Kontroluje všetky reklamy s effective_status='ACTIVE' (requires only ads_read).
    """
    # --- DEMO MODE REMOVED ---


    logging.info(f"Checking account {account_id} with strategy: {check_strategy}...")
    
    issues = []
    
    # Create session to track usage
    meta_session = MetaSession()
    
    acct_name = get_ad_account_name(meta_session, account_id, access_token)
    
    # 1. Získať zoznam reklám
    logging.info(f"[{acct_name}] Fetching ACTIVE ads (Status-Based)...")
    active_ids = fetch_active_ads_by_status(meta_session, account_id, access_token)
    
    if not active_ids:
        logging.info(f"[{acct_name}] No relevant ads found. Skipping detailed check.")
        return []

    logging.info(f"[{acct_name}] Found {len(active_ids)} ads to check. Fetching full details...")

    # 2. Získať plné detaily (vrátane linkov) a pozbierať všetky (aid, cname, link)
    ad_links = []  # zoznam (aid, cname, link)
    batch_size = 50
    for i in range(0, len(active_ids), batch_size):
        batch_ids = active_ids[i:i+batch_size]

        details = fetch_ads_details_batch(meta_session, batch_ids, access_token)

        for aid, ad_data in details.items():
            cname = ad_data.get('campaign', {}).get('name', 'Unknown Campaign')
            for link in extract_links_from_ad(ad_data):
                ad_links.append((aid, cname, link))

    # 3. Deduplikácia: každú unikátnu URL kontrolujeme len raz, a to PARALELNE.
    #    Toto je hlavné zrýchlenie - predtým sa kontrolovalo sekvenčne jedna po druhej,
    #    takže veľký účet (stovky odkazov) alebo pomalé weby (timeout 10s) trvali minúty.
    unique_links = list({link for (_, _, link) in ad_links})
    logging.info(f"[{acct_name}] {len(ad_links)} odkazov ({len(unique_links)} unikátnych) - kontrolujem paralelne...")

    # Thread-local session: každé vlákno má vlastnú session (requests.Session nie je
    # bezpečná na súbežné použitie), pričom si zachováme keep-alive aj retry stratégiu.
    thread_local = threading.local()

    def _get_session():
        s = getattr(thread_local, "session", None)
        if s is None:
            s = get_retry_session()
            thread_local.session = s
        return s

    def _check(link):
        return link, check_url_health(link, session=_get_session())

    url_results = {}
    if unique_links:
        workers = min(URL_CHECK_WORKERS, len(unique_links))
        with ThreadPoolExecutor(max_workers=workers) as executor:
            for link, result in executor.map(_check, unique_links):
                url_results[link] = result

    # 4. Vyhodnotenie per reklama/odkaz (dedup sa týka len sieťových volaní,
    #    reporting zostáva rovnaký - jeden záznam na každý výskyt problému v reklame).
    for aid, cname, link in ad_links:
        status_code, err_msg = url_results.get(link, (None, None))

        # STRICT MODE: Report ONLY 404 and 503
        if status_code != 404 and status_code != 503:
            continue

        logging.error(f"[{acct_name}] ISSUE in Active Ad {aid}: {link} ({err_msg})")
        issues.append({
            "account_id": account_id,
            "account_name": acct_name,
            "campaign_name": cname,
            "ad_id": aid,
            "url": link,
            "error": err_msg,
            "timestamp": datetime.now().isoformat(),
            "clicks": -1
        })

    logging.info(f"[{acct_name}] Check finished. Total issues found: {len(issues)}")
    return issues

if __name__ == "__main__":
    print("Run via manual test script.")
