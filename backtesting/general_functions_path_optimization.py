import pandas as pd
import numpy as np
import yfinance as yf
import os 
import general_functions_stocks as gfs
import general_functions_options as gfo
import general_functions_margin as gfm

# ==========================================
# HILFSFUNKTION FÜR SEQUENCE OF RETURNS
# ==========================================
# ==========================================
# HILFSFUNKTION FÜR SEQUENCE OF RETURNS
# ==========================================
def _apply_reverse_sequence(price_series):
    """
    Nimmt eine Preis-Series, berechnet die Renditen, kehrt deren 
    Reihenfolge um und baut einen synthetischen Preisverlauf auf.
    Der ursprüngliche Datetime-Index bleibt dabei chronologisch intakt!
    """
    # 0. Daten bereinigen: Füllt Lücken mit dem Preis des Vortags
    clean_series = price_series.ffill().bfill()
    
    # 1. Tägliche Renditen berechnen (der allererste Tag ist immer NaN)
    returns = clean_series.pct_change()
    
    # Wir nehmen alle Renditen AB Tag 2 (iloc[1:]), füllen mögliche restliche Lücken mit 0% Rendite
    valid_returns = returns.iloc[1:].fillna(0)
    
    # 2. Reihenfolge der Renditen komplett umkehren
    returns_reversed = valid_returns.iloc[::-1].reset_index(drop=True)
    
    # 3. Synthetischen Kursverlauf vom Original-Startpunkt aus neu aufbauen
    synthetic_prices = [clean_series.iloc[0]]
    for r in returns_reversed:
        synthetic_prices.append(synthetic_prices[-1] * (1 + r))
        
    # Jetzt haben wir garantiert exakt die gleiche Anzahl an Preisen wie an Datums-Einträgen
    return pd.Series(synthetic_prices, index=price_series.index)


# NEU: Parameter reverse_sequence hinzugefügt
def get_path_optimization(ticker, instrument, strategy, cycle, mode, start_date, end_date, options_type=None, leverage=None, over100k=None, reverse_sequence=False):
    '''
    mode = fractional_shares
    '''
    if strategy == 'buy_and_hold':
        
        # ==========================================
        # DATEN LADEN & INDEX VORBEREITEN
        # ==========================================
        if instrument == 'stock':
            raw_data = gfs.load_stock(ticker, start_date, end_date)
            if 'DATE' in raw_data.columns:
                raw_data = raw_data.set_index('DATE')
            raw_data.index = pd.to_datetime(raw_data.index)
            
            prices = raw_data['Close']
            
            # UMKEHRUNG DER RENDITEN
            if reverse_sequence:
                prices = _apply_reverse_sequence(prices)

        elif instrument == 'option':
            options_ts, options_raw = gfo.get_option_timeseries(ticker, strategy, cycle, options_type, leverage, start_date, end_date)
            raw_data = gfo.get_option_wealth(options_ts, options_raw, 'fractional_shares', ticker, options_type)
            if 'DATE' in raw_data.columns:
                raw_data = raw_data.set_index('DATE')
            raw_data.index = pd.to_datetime(raw_data.index)
            
            prices = raw_data['WEALTH']
            
            # UMKEHRUNG DER RENDITEN
            if reverse_sequence:
                prices = _apply_reverse_sequence(prices)
        
        # ==========================================
        # MARGIN LOGIK
        # ==========================================
        elif instrument == 'margin':
            full_data = gfm.get_margin_timeseries(ticker, strategy, leverage, options_type, start_date, end_date, over100k)

            prices = full_data['Close']
            rates = full_data['Margin Rate']
            # UMKEHRUNG DER RENDITEN (Muss VOR der Schleife passieren!)
            if reverse_sequence:
                prices = _apply_reverse_sequence(prices)
                rates = pd.Series(rates.values[::-1], index=rates.index)
                
            
            days_passed = full_data['Days_Passed'] 
            
            key_options = gfo.get_key_options(gfo.load_options(ticker, options_type), strategy, 'min_dte', options_type, leverage, start_date, end_date)
            roll_idx = key_options.groupby('EXPIRE_DATE')['DATE'].idxmin()
            rebalancing_dates = key_options.loc[roll_idx]
            rebalance_dates = set(rebalancing_dates['DATE'].dt.normalize())
            
            # NEU: Die ersten Handelstage eines Monats für den Wiedereinstieg identifizieren
            first_days_of_month = set(full_data.groupby([full_data.index.year, full_data.index.month]).head(1).index.normalize())
            
            paths_dict = {}

            max_start_date = pd.to_datetime(end_date) - pd.DateOffset(years=5)
            for i in range(len(full_data)):
                start_date_obj = full_data.index[i]
                
                if start_date_obj > max_start_date:
                    break 
                
                end_date_5y = start_date_obj + pd.DateOffset(years=5)
                end_i = full_data.index.searchsorted(end_date_5y, side='right') - 1

                current_equity = 100.0 
                current_loan = current_equity * (leverage - 1)
                
                # Hier greift nun der umgekehrte Kursverlauf (prices)
                current_shares = (current_equity * leverage) / prices.iloc[i]
                cumulative_interest = 0.0
                
                # NEU: Margin Call Status für diesen Pfad
                margin_call = False
                residual_equity = 0.0
                
                path_results = []
                
                for j in range(i, end_i+1):
                    current_date = full_data.index[j].normalize()
                    
                    # --------------------------------------------------------
                    # CHECK: Befinden wir uns im Zwangsliquidations-Status?
                    # --------------------------------------------------------
                    if margin_call:
                        if current_date in first_days_of_month:
                            # Wiedereinstieg am Monatsanfang
                            margin_call = False
                            
                            # Hebel wird mit dem Restkapital neu aufgebaut
                            current_loan = residual_equity * (leverage - 1)
                            current_shares = (residual_equity * leverage) / prices.iloc[j]
                            cumulative_interest = 0.0
                            
                            # Der Wert für heute bleibt das Restkapital (wir steigen zum Tagesende ein)
                            path_results.append(residual_equity)
                            continue
                        else:
                            # Wir bleiben draußen auf der Seitenlinie
                            path_results.append(residual_equity)
                            continue
                    
                    # --------------------------------------------------------
                    # REGULÄRE BERECHNUNG (Wenn investiert)
                    # --------------------------------------------------------
                    # Zinsen basieren weiterhin chronologisch auf den echten Margin-Rates dieses Datums!
                    daily_interest = (current_loan * rates.iloc[j] / 360) * days_passed.iloc[j]
                    cumulative_interest += daily_interest
                    
                    pos_value = current_shares * prices.iloc[j]
                    equity = pos_value - (current_loan + cumulative_interest)
                    
                    # MARGIN CALL AUSLÖSUNG
                    if gfm.critical_value(current_loan + cumulative_interest, 0.25) > pos_value:
                        margin_call = True
                        # Restwert sichern (mindestens 0, falls der Markt brutal eröffnet)
                        residual_equity = max(0.0, equity) 
                        path_results.append(residual_equity)
                        continue 
                    
                    path_results.append(equity)
                    
                    # REBALANCING CHECK
                    if current_date in rebalance_dates:
                        current_loan = equity * (leverage - 1)
                        current_shares = (equity * leverage) / prices.iloc[j]
                        cumulative_interest = 0.0 
            
                paths_dict[f'start_{start_date_obj.date()}'] = pd.Series(path_results)

            paths_df = pd.DataFrame(paths_dict)
            min_required_paths = int(len(paths_df.columns) * 0.9)
            paths_df = paths_df.dropna(thresh=min_required_paths)
            
            paths_df['MEDIAN_VALUES'] = paths_df.median(axis=1, skipna=True) - 100
            paths_df = paths_df.iloc[:-2]
            paths_df.to_excel('margin_paths.xlsx')  
            return paths_df

        # ==============================================================
        # OPTION & STOCK LOGIK (Restliche Berechnung)
        # ==============================================================

        max_start_date = pd.to_datetime(end_date) - pd.DateOffset(years=5)
        paths_dict = {}
     
        for i in range(len(prices)):
            start_date_obj = raw_data.index[i] 
            
            if start_date_obj > max_start_date:
                break

            start_price = prices.iloc[i]
            end_date_5y = start_date_obj + pd.DateOffset(years=5)
            
            path_prices = prices.loc[start_date_obj : end_date_5y]
            path_name = f"start_{start_date_obj.date()}"
            
            normalized_path = (path_prices / start_price) * 100 
            
            paths_dict[path_name] = pd.Series(normalized_path.values)

        paths_df = pd.DataFrame(paths_dict)
        min_required_paths = int(len(paths_df.columns) * 0.9)
        paths_df = paths_df.dropna(thresh=min_required_paths)

        paths_df['MEDIAN_VALUES'] = paths_df.median(axis=1, skipna=True) - 100
        paths_df = paths_df.iloc[:-2]
        return paths_df

    elif strategy == 'monthly':
        return #to do
    







import pandas as pd
import numpy as np
from scipy import stats
import warnings # NEU: Um harmlose Rechenwarnungen abzufangen

# ==========================================
# ROBUSTE STATISTISCHE SIGNIFIKANZPRÜFUNG
# ==========================================
def calculate_path_metrics(paths_df):
    """
    Berechnet die Gesamtrendite und die Sharpe Ratio für jeden einzelnen 5-Jahres-Pfad.
    """
    # 1. Wir nehmen NUR Spalten, die explizit Pfade sind (beginnen mit 'start_')
    path_cols = [c for c in paths_df.columns if str(c).startswith('start_')]
    df = paths_df[path_cols].copy()
    
    df = df.apply(pd.to_numeric, errors='coerce')
    
    # FIX: Da 5-Jahres-Pfade unterschiedlich viele Handelstage haben (z.B. 1258 vs 1260),
    # stehen am Ende mancher Spalten NaNs. ffill() zieht den letzten echten Kurs bis ans Ende durch!
    terminal_values = df.ffill().iloc[-1]
    total_returns = (terminal_values / 100) - 1
    
    # 2. Sharpe Ratio je Pfad
    daily_returns = df.pct_change()
    daily_returns = daily_returns.replace([np.inf, -np.inf], np.nan)
    
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", category=RuntimeWarning)
        std_dev = daily_returns.std()
        mean_ret = daily_returns.mean()
        
    std_dev = std_dev.replace(0, np.nan) 
    sharpe_ratios = (mean_ret / std_dev) * np.sqrt(252)
    
    return total_returns.dropna(), sharpe_ratios.dropna()




def run_significance_tests(df_a, name_a, df_b, name_b):
    """
    Führt einen gepaarten t-Test für Rendite und Sharpe Ratio durch.
    """
    ret_a, sharpe_a = calculate_path_metrics(df_a)
    ret_b, sharpe_b = calculate_path_metrics(df_b)
    
    print(f"\n{'='*50}")
    print(f"STATISTISCHER TEST: {name_a} vs. {name_b}")
    
    # FIX: Datumsformat '%Y-%m-%d' hinzugefügt, um die UserWarning zu beheben
    def clean_idx(idx):
        date_strs = [str(x).replace('start_', '').split(' ')[0] for x in idx]
        return pd.to_datetime(date_strs, format='%Y-%m-%d', errors='coerce')
        
    ret_a.index = clean_idx(ret_a.index)
    ret_b.index = clean_idx(ret_b.index)
    sharpe_a.index = clean_idx(sharpe_a.index)
    sharpe_b.index = clean_idx(sharpe_b.index)
    
    # Versuche Schnittmenge der exakten Start-Tage zu finden
    common_cols = ret_a.index.intersection(ret_b.index).dropna()
    
    if len(common_cols) > 50:
        print(f"Exakter Datums-Abgleich erfolgreich! Anzahl Pfade: {len(common_cols)}")
        val_ret_a = ret_a[common_cols].values
        val_ret_b = ret_b[common_cols].values
        val_shp_a = sharpe_a[common_cols].values
        val_shp_b = sharpe_b[common_cols].values
    else:
        # Fallback: Chronologischer Vergleich nach Position
        min_len = min(len(ret_a), len(ret_b))
        if min_len < 30:
            print(f"FEHLER: Zu wenige Pfade generiert! ({name_a}: {len(ret_a)}, {name_b}: {len(ret_b)})")
            return
            
        print(f"Start-Daten weichen leicht ab. Nutze chronologischen Abgleich. Anzahl Pfade: {min_len}")
        val_ret_a = ret_a.iloc[:min_len].values
        val_ret_b = ret_b.iloc[:min_len].values
        val_shp_a = sharpe_a.iloc[:min_len].values
        val_shp_b = sharpe_b.iloc[:min_len].values
    
    print(f"{'-'*50}")
    
    # t-Test für Rendite
    t_stat_ret, p_val_ret = stats.ttest_rel(val_ret_a, val_ret_b, nan_policy='omit')
    
    print(f"--> RENDITE (Total Return):")
    print(f"    t-Statistik: {t_stat_ret:.4f} | p-Wert: {p_val_ret:.4e}")
    if p_val_ret < 0.05:
        winner = name_a if t_stat_ret > 0 else name_b
        print(f"    ERGEBNIS: Signifikanter Unterschied! ({winner} ist besser)")
    else:
        print("    ERGEBNIS: KEIN statistisch signifikanter Unterschied.")
        
    # t-Test für Sharpe Ratio
    t_stat_sharpe, p_val_sharpe = stats.ttest_rel(val_shp_a, val_shp_b, nan_policy='omit')
    
    print(f"\n--> SHARPE RATIO:")
    print(f"    t-Statistik: {t_stat_sharpe:.4f} | p-Wert: {p_val_sharpe:.4e}")
    if p_val_sharpe < 0.05:
        winner = name_a if t_stat_sharpe > 0 else name_b
        print(f"    ERGEBNIS: Signifikanter Unterschied! ({winner} ist besser)")
    else:
        print("    ERGEBNIS: KEIN statistisch signifikanter Unterschied.")
    print(f"{'='*50}\n")



def calculate_historical_kelly_optimum(ticker, target_date, effr_df=None, lookback_years=5):
    """
    Berechnet das Kelly-Optimum (f*) basierend auf historischen Daten VOR dem target_date.
    Nutzt den durchschnittlichen EFFR-Zins des Lookback-Zeitraums als risikofreien Zins,
    falls ein DataFrame (effr_df) übergeben wird.
    """
    import yfinance as yf
    import pandas as pd
    
    end_date = pd.to_datetime(target_date)
    start_date = end_date - pd.DateOffset(years=lookback_years)
    
    print(f"Lade historische Daten für {ticker} von {start_date.date()} bis {end_date.date()} zur Kelly-Berechnung...")
    df = yf.download(ticker, start=start_date, end=end_date, progress=False)
    
    if df.empty:
        print(f"Fehler: Keine Aktien-Daten für {ticker} gefunden.")
        return None
        
    if isinstance(df.columns, pd.MultiIndex):
        close_prices = df['Close'][ticker]
    else:
        close_prices = df['Close']
        
    daily_returns = close_prices.pct_change().dropna()
    
    mean_daily_return = daily_returns.mean()
    var_daily_return = daily_returns.var()
    
    annualized_return = mean_daily_return * 252
    annualized_variance = var_daily_return * 252
    
    # ----------------------------------------------------
    # Dynamischer Zins aus der übergebenen Excel-Datei
    # ----------------------------------------------------
    if effr_df is not None and not effr_df.empty:
        effr_window = effr_df.loc[start_date:end_date]
        if effr_window.empty:
            print("Warnung: Keine EFFR-Daten für dieses Zeitfenster gefunden. Nutze 2% Standard.")
            risk_free_rate = 0.02
        else:
            # EFFR ist in Prozent (z.B. 2.5), wir brauchen Dezimal (0.025)
            risk_free_rate = effr_window['EFFR'].mean() / 100.0
    else:
        # Fallback, falls keine Zinsdaten übergeben wurden
        risk_free_rate = 0.02
    
    # Kelly-Formel: f* = (mu - r) / sigma^2
    kelly_f = (annualized_return - risk_free_rate) / annualized_variance
    
    print(f"--- Kelly-Parameter für {ticker} am {target_date} ---")
    print(f"Annualisierte Rendite (mu):  {annualized_return*100:.2f}%")
    print(f"Annualisierte Varianz (sig²): {annualized_variance*100:.2f}%")
    if effr_df is not None:
        print(f"Risikofreier Zins (EFFR):    {risk_free_rate*100:.2f}% (Durchschnitt {lookback_years} Jahre)")
    else:
        print(f"Risikofreier Zins (Statisch):{risk_free_rate*100:.2f}%")
    print(f"-> THEORETISCHER KELLY-HEBEL: {kelly_f:.2f}x\n")
    
    return kelly_f


if __name__ == "__main__":
    start_date = "2012-01-01"
    end_date = "2023-12-31"
    ticker = 'SPY'
    type = 'call'
    leverage = 2
    strategy = 'buy_and_hold'
    cycle = 'min_dte'
    mode = 'fractional_shares'
    instrument = 'margin'
    over100k = True

    # Test-Aufruf mit umgekehrter Renditeabfolge:
    a = get_path_optimization(ticker, instrument, strategy, cycle, mode, start_date, end_date, type, leverage, over100k=over100k, reverse_sequence=True)
    print(a)