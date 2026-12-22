import logging
import os

def parse_radios_from_env():
    """
    Parse radio configuration from RADIOS environment variable.
    
    Format: comma-separated list of radio identifiers (e.g., "be.mnmhits,be.mnm,be.studiobrussel")
    Each identifier will be converted to a radio name: "be.mnmhits" -> "MNM Hits - Live Radio"
    
    Returns:
        dict: Dictionary mapping radio names to identifiers, or None if env var not set
    """
    radios_env = os.getenv('RADIOS')
    if not radios_env:
        return None
    
    radios = {}
    radio_identifiers = [r.strip() for r in radios_env.split(',') if r.strip()]
    
    # Map identifiers to human-readable names
    identifier_to_name = {
        'be.mnmhits': 'MNM Hits - Live Radio',
        'be.mnm': 'MNM - Live Radio',
        'be.studiobrussel': 'Studio Brussel (StuBru) - Live Radio',
        'be.qmusic': 'Qmusic - Live Radio',
        'be.willy': 'Willy Radio - Live Radio',
        'be.willyclassx': 'Willy Class X - Live Radio',
        'be.joe': 'JOE - Live Radio',
        'be.r1': 'Radio 1 - Live Radio',
        'be.ketnet': 'Ketnet Hits - Live Radio',
        'be.studiobrusseldetijdloze': 'StuBru - De Tijdloze - Live Radio',
        'be.studiobrusselbruut': 'StuBru - Bruut - Live Radio',
        'be.vuurland': 'StuBru - Vuurland - Live Radio',
        'be.topretroarena': 'TOPradio - TOPretroarena - Live Radio',
        'be.topselection': 'TOPradio - TOPtechno - Live Radio',
        'be.topschaamteloos': 'TOPradio - TOPschaamteloos - Live Radio',
        'be.topbam': 'TOPradio - TOPbam - Live Radio',
        'be.topradio': 'TOPradio - Live Radio',
        'be.studiobrusselikluisterbelgisch': 'StuBru - Ik Luister Belgisch - Live Radio',
        'be.studiobrusseluntz': 'StuBru - UNTZ - Live Radio',
        'be.stubrudejarennul': 'StuBru - De Jaren Nul - Live Radio'
    }
    
    for identifier in radio_identifiers:
        # Use predefined name if available, otherwise create a generic name
        name = identifier_to_name.get(identifier, f"{identifier} - Live Radio")
        radios[name] = identifier
    
    logging.info(f"Loaded {len(radios)} radios from RADIOS environment variable")
    return radios
