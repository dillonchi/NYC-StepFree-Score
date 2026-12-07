import os
import time
import requests
import pandas as pd

# Data source configuration with optional API domains
DATASETS = {
    "pedestrian_ramps": {
        "id": "u7ws-2dus",
        "name": "Pedestrian Ramp Locations",
        "url": "https://data.cityofnewyork.us/resource/u7ws-2dus.json"
    },
    "accessible_signals": {
        "id": "umfn-twbz",
        "name": "Accessible Pedestrian Signals",
        "url": "https://data.cityofnewyork.us/resource/umfn-twbz.json"
    },
    "elevation_points": {
        "id": "szwg-xci6",
        "name": "Planimetric Elevation Points",
        "url": "https://data.cityofnewyork.us/resource/szwg-xci6.json"
    },
    "parks_accessibility": {
        "id": "e4ej-j6hn",
        "name": "Directory of Accessible Parks",
        "url": "https://data.cityofnewyork.us/resource/e4ej-j6hn.json"
    },
    "elevator_inspections": {
        "id": "dedp-nh8d",
        "name": "DOB Elevator Inspections",
        "url": "https://data.cityofnewyork.us/resource/dedp-nh8d.json"
    },
    "mta_subway_accessibility": {
        "id": "thh2-syn7",
        "name": "MTA Subway Accessible Station Availability",
        "url": "https://data.ny.gov/resource/thh2-syn7.json"
    },
    "pedestrian_demand": {
        "id": "fwpa-qxaf",
        "name": "Pedestrian Mobility Plan Demand",
        "url": "https://data.cityofnewyork.us/resource/fwpa-qxaf.json"
    }
}

def fetch_paginated_dataset(dataset_key: str, chunk_size: int = 2000, max_records: int = 10000) -> pd.DataFrame:
    """
    Fetch records in paginated chunks to handle datasets with >500 rows 
    without causing API timeouts or 503 errors.
    """
    dataset_info = DATASETS.get(dataset_key)
    if not dataset_info:
        raise ValueError(f"Dataset key '{dataset_key}' not recognized.")
    
    print(f"--> Fetching full dataset: {dataset_info['name']} (ID: {dataset_info['id']})")
    
    all_records = []
    offset = 0
    headers = {"User-Agent": "Mozilla/5.0"}
    output_dir = "data/raw"
    os.makedirs(output_dir, exist_ok=True)
    file_path = os.path.join(output_dir, f"{dataset_key}.json")

    while offset < max_records:
        url = f"{dataset_info['url']}?$limit={chunk_size}&$offset={offset}"
        
        # Retry mechanism for API robustness
        success = False
        for attempt in range(3):
            try:
                response = requests.get(url, headers=headers, timeout=15)
                if response.status_code == 200:
                    chunk = response.json()
                    success = True
                    break
                elif response.status_code == 503:
                    time.sleep(1.5)  # Backoff wait if API server is busy
            except Exception as e:
                time.sleep(1)
        
        if not success or not chunk:
            break
        
        all_records.extend(chunk)
        print(f"    Fetched rows {offset} to {offset + len(chunk)}...")
        
        # If returned chunk is smaller than requested limit, we've hit the end of data
        if len(chunk) < chunk_size:
            break
            
        offset += chunk_size
        time.sleep(0.2)  # Gentle delay between chunks to avoid rate limiting

    if all_records:
        df = pd.DataFrame(all_records)
        df.to_json(file_path, orient="records", indent=2)
        print(f"    Successfully saved TOTAL {len(df)} rows to {file_path}\n")
    else:
        print(f"    [Notice] API un-reachable right now. Keeping existing raw/fallback data for {dataset_key}.\n")
        if os.path.exists(file_path):
            df = pd.read_json(file_path)
        else:
            df = pd.DataFrame()
            
    return df

if __name__ == "__main__":
    # Example: Ingest up to 5,000 records per dataset for fast execution during workshop
    for key in DATASETS:
        fetch_paginated_dataset(key, chunk_size=1000, max_records=5000)
