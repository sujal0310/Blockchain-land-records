/*
 * Hyperledger Fabric v2.5 Chaincode: landRecordContract.js
 * Implements Section 6.7 Smart Contract Execution & Endorsement Logic
 * Endorsement Policy: AND('SubRegistrarMSP.peer', 'RevenueDeptMSP.peer')
 */
'use strict';

const { Contract } = require('fabric-contract-api');

class LandRecordContract extends Contract {
    async initLedger(ctx) {
        const genesis = {
            assetType: 'LandParcelRecord',
            ulpin: '27140900123456',
            surveyNumber: '42/1A',
            district: 'Pune',
            currentOwnerHash: '9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08',
            deedSha256Hash: '4b227777d4dd1fc61c6f884f48641d02b4d121d3fd328cb08b5531fcacdabf8a',
            offChainStorageUri: 'ipfs://QmYwAPJzv5CZsnA625s3Xf2nemtYgPpHdWEz79ojWnPbdG',
            encumbranceStatus: 'CLEAR',
            endorsedBy: ['SRO_PUNE_04', 'TEHSILDAR_HAVELI'],
            previousTxId: 'a81f39c04e72b19d843c12f90e4b671a',
        };
        await ctx.stub.putState(genesis.ulpin, Buffer.from(JSON.stringify(genesis)));
    }

    async transferOwnership(
        ctx,
        ulpin,
        sellerHash,
        newOwnerHash,
        deedSha256,
        offChainUri,
        endorsementMeta
    ) {
        if (!/^\d{14}$/.test(ulpin)) {
            throw new Error('Invalid ULPIN ' + ulpin + ': must be 14 digits');
        }
        const parcelBytes = await ctx.stub.getState(ulpin);
        if (!parcelBytes || parcelBytes.length === 0) {
            throw new Error('ULPIN ' + ulpin + ' does not exist on ledger');
        }
        const parcel = JSON.parse(parcelBytes.toString());
        if (parcel.encumbranceStatus !== 'CLEAR') {
            throw new Error('Transfer blocked: parcel status is ' + parcel.encumbranceStatus);
        }
        if (parcel.currentOwnerHash !== sellerHash) {
            throw new Error('Seller identity hash does not match current recorded owner');
        }
        if (!/^[a-f0-9]{64}$/i.test(deedSha256)) {
            throw new Error('Invalid SHA-256 document digest format');
        }

        parcel.previousTxId = ctx.stub.getTxID();
        parcel.currentOwnerHash = newOwnerHash;
        parcel.deedSha256Hash = deedSha256;
        parcel.offChainStorageUri = offChainUri;
        parcel.endorsedBy = JSON.parse(endorsementMeta);
        parcel.committedAt = new Date(ctx.stub.getTxTimestamp().seconds.low * 1000).toISOString();

        await ctx.stub.putState(ulpin, Buffer.from(JSON.stringify(parcel)));
        ctx.stub.setEvent('OwnershipTransferred', Buffer.from(JSON.stringify({
            ulpin,
            txId: parcel.previousTxId,
            deedSha256Hash: deedSha256,
            committedAt: parcel.committedAt,
        })));
        return JSON.stringify(parcel);
    }

    async getHistoryForKey(ctx, ulpin) {
        const iterator = await ctx.stub.getHistoryForKey(ulpin);
        const results = [];
        while (true) {
            const res = await iterator.next();
            if (res.value) {
                results.push({
                    txId: res.value.txId,
                    timestamp: res.value.timestamp,
                    isDelete: res.value.isDelete,
                    record: JSON.parse(res.value.value.toString('utf8')),
                });
            }
            if (res.done) {
                await iterator.close();
                return JSON.stringify(results);
            }
        }
    }
}

module.exports = LandRecordContract;
