export const DONATION_AD_URL = 'https://directyp.org/4/cefa8917f04429bd02a5e67f6f2c3dad';

// Los QR locales codifican la dirección tal como se muestra en el panel.
export const DONATION_COINS = [
  {
    id: 'xrp', symbol: 'XRP', network: 'XRP Ledger',
    address: 'rJDUxMH38hxrZxTZjyEFKVXAtYJuo8fzw6', qr: '/assets/donations/xrp.png'
  },
  {
    id: 'xlm', symbol: 'XLM', network: 'Stellar',
    address: 'GB4JUZHARWL6OMIGUGR4BJQGR37U2OKCPPQPMNOCPKI54WRQZXXPHYC6', qr: '/assets/donations/xlm.png'
  },
  {
    id: 'usdc', symbol: 'USDC', network: 'Avalanche C-Chain (AVAXC)',
    address: '0xb614d4FfC4BBA74F230f84f5451e29d64Cd5185E', qr: '/assets/donations/usdc.png'
  },
  {
    id: 'hbar', symbol: 'HBAR', network: 'Hedera',
    address: '0.0.10959222', qr: '/assets/donations/hbar.png'
  }
];

/** ¿Ya hay al menos una dirección pública? */
export const DONATIONS_READY = DONATION_COINS.some(coin => Boolean(coin.address));
