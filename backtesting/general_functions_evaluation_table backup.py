import os
import pandas as pd


    

def get_max_drawdown_duration(series):
    """
    Berechnet die maximale Dauer eines Drawdowns in Handelstagen (Reihen).
    """
    hwm = series.cummax()  # High Water Mark (bisheriges Allzeithoch)
    is_drawdown = series < hwm  # True, wenn wir unter dem Allzeithoch sind
    
    # Gruppiert aufeinanderfolgende Drawdown-Tage und summiert sie
    # Jedes Mal, wenn ein neues Hoch erreicht wird (~is_drawdown), beginnt eine neue Gruppe
    drawdown_duration = is_drawdown.groupby((~is_drawdown).cumsum()).sum()
    
    return drawdown_duration.max()



def get_evaluation_table(start_date, end_date, leverage, etf, letf, margin, leaps):
    # Berechnung der Key Ratios
    total_returns = {
        'etf_return': etf['INDEXED_0'].iloc[-1],
        'letf_return': letf['INDEXED_0'].iloc[-1],
        'margin_return': margin['INDEXED_0'].iloc[-1],
        'leaps_return': leaps['INDEXED_0'].iloc[-1]
    }
    
    
    length_years = (pd.to_datetime(end_date) - pd.to_datetime(start_date)).days / 365

    cagr = {
        'etf_cagr': (etf['Close'].iloc[-1] / etf['Close'].iloc[0]) ** (1 / (length_years)) - 1,
        'letf_cagr': (letf['Close'].iloc[-1] / letf['Close'].iloc[0]) ** (1 / (length_years)) - 1,
        'margin_cagr': (margin['Close_Margin'].iloc[-1] / margin['Close_Margin'].iloc[0]) ** (1 / (length_years)) - 1,
        'leaps_cagr': (leaps['WEALTH'].iloc[-1] / leaps['WEALTH'].iloc[0]) ** (1 / (length_years)) - 1
    }

    terminal_wealth = {
        'etf_wealth': (etf['INDEXED_0'].iloc[-1] / 100 + 1) * 1000,
        'letf_wealth': (letf['INDEXED_0'].iloc[-1] / 100 + 1) * 1000,
        'margin_wealth': (margin['INDEXED_0'].iloc[-1] / 100 + 1) * 1000,
        'leaps_wealth': (leaps['INDEXED_0'].iloc[-1] / 100 + 1) * 1000
    }



    current_dir = os.path.dirname(os.path.abspath(__file__))
    file_path = os.path.join(current_dir, '..', '..', 'data', 'EFFR_rates.xlsx')
    effr_data = pd.read_excel(file_path)

    effr_data = effr_data.rename(columns={'Effective Date': 'Date',
                                          'Rate (%)': 'Rate'})
    
    effr_data['Date'] = pd.to_datetime(effr_data['Date'])
    effr_data = effr_data[['Date', 'Rate']]
    effr_data = effr_data[(effr_data['Date'] >= start_date) & (effr_data['Date'] <= end_date)]
    effr_data['Rate'] = (effr_data['Rate'].mean()/100) / 252

    sharpe_ratios = {
        'etf_sharpe': (etf['INDEXED_100'].pct_change().mean() - effr_data['Rate'].mean()) / etf['INDEXED_100'].pct_change().std() * (252 ** 0.5),
        'letf_sharpe': (letf['INDEXED_100'].pct_change().mean() - effr_data['Rate'].mean()) / letf['INDEXED_100'].pct_change().std() * (252 ** 0.5),
        'margin_sharpe': (margin['INDEXED_100'].pct_change().mean() - effr_data['Rate'].mean()) / margin['INDEXED_100'].pct_change().std() * (252 ** 0.5),
        'leaps_sharpe': (leaps['INDEXED_100'].pct_change().mean() - effr_data['Rate'].mean()) / leaps['INDEXED_100'].pct_change().std() * (252 ** 0.5)
    }   

    sortino_ratios = {
        'etf_sortino': (etf['INDEXED_100'].pct_change().mean() - effr_data['Rate'].mean()) / etf['INDEXED_100'].pct_change()[etf['INDEXED_100'].pct_change() < 0].std() * (252 ** 0.5),
        'letf_sortino': (letf['INDEXED_100'].pct_change().mean() - effr_data['Rate'].mean()) / letf['INDEXED_100'].pct_change()[letf['INDEXED_100'].pct_change() < 0].std() * (252 ** 0.5),
        'margin_sortino': (margin['INDEXED_100'].pct_change().mean() - effr_data['Rate'].mean()) / margin['INDEXED_100'].pct_change()[margin['INDEXED_100'].pct_change() < 0].std() * (252 ** 0.5),
        'leaps_sortino': (leaps['INDEXED_100'].pct_change().mean() - effr_data['Rate'].mean()) / leaps['INDEXED_100'].pct_change()[leaps['INDEXED_100'].pct_change() < 0].std() * (252 ** 0.5)
    }

    mdd = {
        'etf_mdd': (etf['INDEXED_100'] / etf['INDEXED_100'].cummax() - 1).min(),
        'letf_mdd': (letf['INDEXED_100'] / letf['INDEXED_100'].cummax() - 1).min(),
        'margin_mdd': (margin['INDEXED_100'] / margin['INDEXED_100'].cummax() - 1).min(),
        'leaps_mdd': (leaps['INDEXED_100'] / leaps['INDEXED_100'].cummax() - 1).min()
    }

    ddd = {
        'etf_ddd': get_max_drawdown_duration(etf['INDEXED_100']),
        'letf_ddd': get_max_drawdown_duration(letf['INDEXED_100']),
        'margin_ddd': get_max_drawdown_duration(margin['INDEXED_100']),
        'leaps_ddd': get_max_drawdown_duration(leaps['INDEXED_100'])
    }


    # ---------------- NEUER BLOCK FÜR DEN RENDITEABSCHLAG ----------------
    leverage_factor = leverage
    theoretical_daily_returns = etf['INDEXED_100'].pct_change() * leverage_factor
    
    # 2. Reibungslosen Brutto-Index aufbauen (Start bei 1)
    theoretical_index = (1 + theoretical_daily_returns).cumprod().dropna()
    
    # 3. CAGR brutto berechnen
    cagr_brutto = (theoretical_index.iloc[-1] / theoretical_index.iloc[0]) ** (1 / length_years) - 1

    # 4. Den isolierten jährlichen Renditeverlust (Abschlag) laut deiner Formel berechnen
    rendite_abschlag = {
        'letf_abschlag': cagr_brutto - cagr['letf_cagr'],
        'margin_abschlag': cagr_brutto - cagr['margin_cagr'],
        'leaps_abschlag': cagr_brutto - cagr['leaps_cagr']
    }

    return total_returns, cagr, terminal_wealth, sharpe_ratios, sortino_ratios, mdd, ddd, rendite_abschlag